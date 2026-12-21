"""Integration interface for pokadot.

An integration adds a third-party system (OBS here; Home Assistant, MPD or anything
else in the future) without touching the server, state engine or config core.

Implement a class with this shape and register it in `App._connect_integrations`:

    class MyIntegration(Integration):
        async def start(self) -> None: ...          # connect / spawn background loops
        async def stop(self) -> None: ...           # shut down, cancel tasks, close sockets
        async def run_action(self, action) -> PressResult: ...   # execute a config action
        def subscribe_states(self, emit) -> None:   # receive a `emit(button_id, state)` callback

Optional hooks:

    async def refresh(self) -> None:                # re-read authoritative state after
                                                    # a config reload (hot-reload)
    @property
    def status(self) -> str:                        # "connected" | "disconnected" | "disabled"
                                                    # surfaced by GET /api/status

Contract:

- `run_action` never raises for expected failures; it returns `PressResult(False, reason)`
  with a short enum reason (`failed`, `timeout`, `busy`, `unavailable`). Reasons reach the
  client; exception text and credentials only reach the log.
- State pushes use the `on` / `off` / `unknown` strings only. `unknown` means the integration
  cannot currently determine the state (for example OBS is disconnected). Pushes are
  change-only from the state engine's point of view; sending an unchanged value is harmless.
- Integrations never touch the frontend, never serialize secrets into API payloads, and must
  reconnect on their own after a dropped connection.
- `start()` must not block startup for long; connecting is done in a background task and
  retried with backoff.
"""

from __future__ import annotations

from typing import Callable, Protocol, runtime_checkable

from ..actions import PressResult

StateEmitter = Callable[[str, str], None]

STATE_ON = "on"
STATE_OFF = "off"
STATE_UNKNOWN = "unknown"


@runtime_checkable
class Integration(Protocol):
    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def run_action(self, action: object) -> PressResult: ...

    def subscribe_states(self, emit: StateEmitter) -> None: ...


class IntegrationBase:
    """Convenience base: stores the emit callback and the connected flag."""

    def __init__(self) -> None:
        self._emit: StateEmitter | None = None
        self.connected = False

    def subscribe_states(self, emit: StateEmitter) -> None:
        self._emit = emit

    def emit(self, button_id: str, state: str) -> None:
        if self._emit is not None:
            self._emit(button_id, state)

    @property
    def status(self) -> str:
        if not getattr(self, "enabled", True):
            return "disabled"
        return "connected" if self.connected else "disconnected"

    async def refresh(self) -> None:
        return None

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None
