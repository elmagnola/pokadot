"""OBS WebSocket v5 integration, hand-rolled on aiohttp (no extra dependency).

Protocol reference: https://github.com/obsproject/obs-websocket/blob/master/docs/generated/protocol.md
Verified against that document: Hello(0)/Identify(1)/Identified(2)/Event(5)/Request(6)/
RequestResponse(7), the SHA256 base64 auth challenge, the event names and fields used for
`obs` state checks, and the request names used by `obs` actions.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
from typing import Any, Callable

from aiohttp import ClientSession, ClientWSTimeout, WSMsgType

from ..actions import PressResult
from ..model import ObsAction, ObsIntegration as ObsSettings
from .base import STATE_OFF, STATE_ON, STATE_UNKNOWN, IntegrationBase

logger = logging.getLogger(__name__)

OP_HELLO = 0
OP_IDENTIFY = 1
OP_IDENTIFIED = 2
OP_EVENT = 5
OP_REQUEST = 6
OP_REQUEST_RESPONSE = 7

RPC_VERSION = 1

INTENT_SCENES = 1 << 2
INTENT_INPUTS = 1 << 3
INTENT_OUTPUTS = 1 << 6
EVENT_SUBSCRIPTIONS = INTENT_SCENES | INTENT_INPUTS | INTENT_OUTPUTS

EVENT_RECORD_STATE = "RecordStateChanged"
EVENT_STREAM_STATE = "StreamStateChanged"
EVENT_PROGRAM_SCENE = "CurrentProgramSceneChanged"
EVENT_INPUT_MUTE = "InputMuteStateChanged"

REQUEST_TIMEOUT_SECONDS = 10.0
CONNECT_TIMEOUT_SECONDS = 10.0
HANDSHAKE_TIMEOUT_SECONDS = 10.0
BACKOFF_START_SECONDS = 1.0
BACKOFF_MAX_SECONDS = 30.0


def build_auth_string(password: str, salt: str, challenge: str) -> str:
    """obs-websocket auth: base64(sha256(base64(sha256(password + salt)) + challenge))."""
    secret = base64.b64encode(hashlib.sha256((password + salt).encode("utf-8")).digest())
    return base64.b64encode(
        hashlib.sha256(secret + challenge.encode("utf-8")).digest()
    ).decode("utf-8")


def _scene_name(event_data: dict[str, Any]) -> str | None:
    return event_data.get("sceneName") or event_data.get("currentProgramSceneName")


class ObsClient:
    """One connection's protocol state: handshake, request/response matching, events."""

    def __init__(self, settings: ObsSettings) -> None:
        self.settings = settings
        self.session: ClientSession | None = None
        self.ws = None
        self._next_id = 0
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._reader: asyncio.Task[None] | None = None
        self.on_event: Callable[[str, dict[str, Any]], None] | None = None

    @property
    def url(self) -> str:
        return f"ws://{self.settings.host}:{self.settings.port}"

    async def connect(self) -> None:
        self.session = ClientSession()
        self.ws = await self.session.ws_connect(
            self.url, timeout=ClientWSTimeout(ws_close=CONNECT_TIMEOUT_SECONDS), heartbeat=None,
            protocols=("obswebsocket.json",),
        )
        hello = await self._receive_json(HANDSHAKE_TIMEOUT_SECONDS)
        if hello.get("op") != OP_HELLO:
            raise ConnectionError(f"expected Hello (op 0), got op {hello.get('op')}")
        await self._identify(hello.get("d") or {})
        self._reader = asyncio.create_task(self._read_loop())

    async def _receive_json(self, timeout: float) -> dict[str, Any]:
        assert self.ws is not None
        message = await asyncio.wait_for(self.ws.receive(), timeout)
        if message.type is not WSMsgType.TEXT:
            raise ConnectionError(f"unexpected websocket message: {message.type.name}")
        return json.loads(message.data)

    async def _identify(self, hello_data: dict[str, Any]) -> None:
        identify: dict[str, Any] = {"rpcVersion": RPC_VERSION, "eventSubscriptions": EVENT_SUBSCRIPTIONS}
        authentication = hello_data.get("authentication")
        if authentication:
            password = self.settings.password
            if not password:
                raise ConnectionError("OBS requires a password but none is configured")
            identify["authentication"] = build_auth_string(
                password, authentication.get("salt", ""), authentication.get("challenge", "")
            )
        assert self.ws is not None
        await self.ws.send_str(json.dumps({"op": OP_IDENTIFY, "d": identify}))
        while True:
            message = await self._receive_json(HANDSHAKE_TIMEOUT_SECONDS)
            if message.get("op") == OP_IDENTIFIED:
                return
            if message.get("op") == OP_EVENT:
                continue
            raise ConnectionError(f"unexpected op during handshake: {message.get('op')}")

    async def request(self, request_type: str, request_data: dict[str, Any] | None = None) -> tuple[bool, Any]:
        if self.ws is None or not self._reader or self._reader.done():
            return False, "not connected"
        self._next_id += 1
        request_id = f"pokadot-{self._next_id}"
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        payload: dict[str, Any] = {"requestType": request_type, "requestId": request_id}
        if request_data:
            payload["requestData"] = request_data
        try:
            await self.ws.send_str(json.dumps({"op": OP_REQUEST, "d": payload}))
            response = await asyncio.wait_for(future, REQUEST_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            self._pending.pop(request_id, None)
            return False, f"{request_type} timed out"
        except Exception as error:  # noqa: BLE001
            self._pending.pop(request_id, None)
            return False, f"{request_type} failed: {type(error).__name__}"
        status = response.get("requestStatus") or {}
        if not status.get("result"):
            return False, f"{request_type} rejected: {status.get('comment') or status.get('code')}"
        return True, response.get("responseData") or {}

    async def _read_loop(self) -> None:
        assert self.ws is not None
        try:
            async for message in self.ws:
                if message.type is not WSMsgType.TEXT:
                    if message.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.ERROR):
                        break
                    continue
                self._dispatch(json.loads(message.data))
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001
            logger.warning("obs: read loop stopped (%s)", type(error).__name__)
        finally:
            self._fail_pending()

    def _dispatch(self, message: dict[str, Any]) -> None:
        op = message.get("op")
        data = message.get("d") or {}
        if op == OP_REQUEST_RESPONSE:
            future = self._pending.pop(data.get("requestId"), None)
            if future is not None and not future.done():
                future.set_result(data)
        elif op == OP_EVENT:
            if self.on_event is not None:
                try:
                    self.on_event(data.get("eventType") or "", data.get("eventData") or {})
                except Exception as error:  # noqa: BLE001
                    logger.warning("obs: event handler failed (%s)", type(error).__name__)

    def _fail_pending(self) -> None:
        for future in list(self._pending.values()):
            if not future.done():
                future.set_exception(ConnectionError("obs disconnected"))
        self._pending.clear()

    async def close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            try:
                await self._reader
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._reader = None
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:  # noqa: BLE001
                pass
            self.ws = None
        self._fail_pending()
        if self.session is not None:
            await self.session.close()
            self.session = None


class ObsIntegration(IntegrationBase):
    """OBS state source + action runner with automatic reconnect."""

    def __init__(self, settings: ObsSettings) -> None:
        super().__init__()
        self.settings = settings
        self._client: ObsClient | None = None
        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self._recording = False
        self._streaming = False
        self._scene: str | None = None
        self._mutes: dict[str, bool] = {}
        self._watched_scenes: set[str] = set()
        self._watched_inputs: set[str] = set()
        self._watched_outputs: set[str] = set()

    def watch(self, sources: "set[str] | list[str]") -> None:
        """Declare which obs sources the state checks care about (re-primed on reconnect)."""
        scenes: set[str] = set()
        inputs: set[str] = set()
        outputs: set[str] = set()
        for source in sources:
            if source.startswith("scene:"):
                scenes.add(source[len("scene:"):])
            elif source.startswith("mute:"):
                inputs.add(source[len("mute:"):])
            elif source in ("recording", "streaming"):
                outputs.add(source)
        self._watched_scenes = scenes
        self._watched_inputs = inputs
        self._watched_outputs = outputs

    async def start(self) -> None:
        self._stopping = False
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run_forever())

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
        await self._teardown()
        self.connected = False

    async def _teardown(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
        self.connected = False

    async def _run_forever(self) -> None:
        backoff = BACKOFF_START_SECONDS
        while not self._stopping:
            client = ObsClient(self.settings)
            client.on_event = self._on_event
            try:
                await client.connect()
            except asyncio.CancelledError:
                await client.close()
                raise
            except Exception as error:  # noqa: BLE001
                await client.close()
                logger.debug("obs: connect failed (%s), retrying in %.0fs", type(error).__name__, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, BACKOFF_MAX_SECONDS)
                continue
            self._client = client
            self.connected = True
            backoff = BACKOFF_START_SECONDS
            logger.info("obs: connected to %s:%s", self.settings.host, self.settings.port)
            try:
                await self._prime_state()
                assert client._reader is not None
                await client._reader
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001
                logger.debug("obs: connection lost (%s)", type(error).__name__)
            finally:
                self.connected = False
                self._client = None
                await client.close()
                self._emit_all_unknown()
            if self._stopping:
                return
            await asyncio.sleep(backoff)

    def _emit_all_unknown(self) -> None:
        for source in self._watched_outputs:
            self.emit(source, STATE_UNKNOWN)
        for source in self._watched_scenes:
            self.emit(f"scene:{source}", STATE_UNKNOWN)
        for source in self._watched_inputs:
            self.emit(f"mute:{source}", STATE_UNKNOWN)

    async def _prime_state(self) -> None:
        assert self._client is not None
        ok, data = await self._client.request("GetRecordStatus")
        if ok:
            self._recording = bool(data.get("outputActive"))
        ok, data = await self._client.request("GetStreamStatus")
        if ok:
            self._streaming = bool(data.get("outputActive"))
        ok, data = await self._client.request("GetCurrentProgramScene")
        if ok:
            self._scene = _scene_name(data)
        if self._watched_inputs:
            for name in self._watched_inputs:
                ok, data = await self._client.request("GetInputMute", {"inputName": name})
                if ok:
                    self._mutes[name] = bool(data.get("inputMuted"))
        self._push_all()

    def _push_all(self) -> None:
        if "recording" in self._watched_outputs:
            self.emit("recording", STATE_ON if self._recording else STATE_OFF)
        if "streaming" in self._watched_outputs:
            self.emit("streaming", STATE_ON if self._streaming else STATE_OFF)
        for scene in self._watched_scenes:
            self.emit(f"scene:{scene}", STATE_ON if self._scene == scene else STATE_OFF)
        for name, muted in self._mutes.items():
            self.emit(f"mute:{name}", STATE_ON if muted else STATE_OFF)

    def _on_event(self, event_type: str, data: dict[str, Any]) -> None:
        if event_type == EVENT_RECORD_STATE:
            self._recording = bool(data.get("outputActive"))
            if "recording" in self._watched_outputs:
                self.emit("recording", STATE_ON if self._recording else STATE_OFF)
        elif event_type == EVENT_STREAM_STATE:
            self._streaming = bool(data.get("outputActive"))
            if "streaming" in self._watched_outputs:
                self.emit("streaming", STATE_ON if self._streaming else STATE_OFF)
        elif event_type == EVENT_PROGRAM_SCENE:
            self._scene = _scene_name(data)
            for scene in self._watched_scenes:
                self.emit(f"scene:{scene}", STATE_ON if self._scene == scene else STATE_OFF)
        elif event_type == EVENT_INPUT_MUTE:
            name = data.get("inputName")
            if not name:
                return
            muted = bool(data.get("inputMuted"))
            self._mutes[name] = muted
            if name in self._watched_inputs:
                self.emit(f"mute:{name}", STATE_ON if muted else STATE_OFF)

    async def run_action(self, action: ObsAction) -> PressResult:
        if self._client is None or not self.connected:
            return PressResult(False, "unavailable")
        ok, detail = await self._client.request(action.request, dict(action.data))
        if not ok:
            logger.warning("obs: request %s failed: %s", action.request, detail)
            return PressResult(False, "failed")
        return PressResult(True)
