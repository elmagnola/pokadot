"""pokadot server application: config, actions, state, API, SSE and static files."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from dataclasses import replace
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, web

from .actions import ActionRunner, PressResult
from .auth import AUTH_COOKIE, COOKIE_MAX_AGE, LOGIN_PATH, load_token, matches
from .config import (
    ConfigError,
    JUSTFILE_NAME,
    LoadResult,
    default_config_dir,
    just_recipe_names,
    load_config,
    theme_path,
    write_section_enabled,
    write_theme_name,
)
from .flavor import make_flavor_routes
from .frontend_sync import stale_frontend_files
from .haptics import HapticsRunner
from .integrations.obs import ObsIntegration
from .keypress_sound import make_sound_routes, sound_files
from .model import (
    DEFAULT_KEYPRESS_SOUND_FOLDER,
    GENERATED_PAGE_IDS,
    PREFERENCE_FLAVOR_NAME,
    PREFERENCE_HAPTICS_NAME,
    PREFERENCE_KEYPRESS_SOUND_NAME,
    PREFERENCE_THEME_NAME,
    PREFERENCE_TOGGLE_VERB,
    Button,
    Config,
    HttpAction,
    JustAction,
    NavAction,
    ObsAction,
    ObsCheck,
    PreferenceAction,
    ShellAction,
    TrackedCheck,
    layout_payload,
    layout_version,
)
from .security import (
    json_response,
    require_json_content_type,
    security_middleware,
    unauthorized,
)
from .server_keys import APP_PORT, AUTH_TOKEN
from .settings_page import files_page, settings_page, themes_page
from .state import StateEngine
from .static import make_static_routes
from .theme_change import ThemeChangeError, resolve_theme_change

logger = logging.getLogger(__name__)

SHIPPED_FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"

CONFIG_POLL_SECONDS = 1.0
POST_PRESS_RECHECK_DELAYS = (0.3, 1.0)
SSE_KEEPALIVE_SECONDS = 15.0

# Preference keys that flip one config.toml boolean, mapped to their table.
TOGGLE_PREFERENCE_SECTIONS = {
    PREFERENCE_KEYPRESS_SOUND_NAME: "keypress-sound",
    PREFERENCE_HAPTICS_NAME: "haptics",
    PREFERENCE_FLAVOR_NAME: "flavor",
}


def _justfile_recipes(config_dir: Path) -> set[str]:
    """Recipes the config dir's justfile defines; empty when it cannot be read."""
    justfile = config_dir / JUSTFILE_NAME
    if not justfile.is_file():
        return set()
    return just_recipe_names(justfile) or set()


def with_generated_pages(config: Config, config_dir: Path) -> Config:
    """Append the built-in Settings pages after the user's own pages."""
    pages = tuple(page for page in config.pages if page.id not in GENERATED_PAGE_IDS) + (
        settings_page(_justfile_recipes(config_dir)),
        files_page(config_dir),
        themes_page(config_dir),
    )
    updated = replace(config, pages=pages)
    return replace(updated, content_version=layout_version(updated))


class ConfigStore:
    def __init__(self, config_dir: Path) -> None:
        self.config_dir = config_dir
        self.current: Config | None = None

    @property
    def config_path(self) -> Path:
        return self.config_dir / "config.toml"

    @property
    def secrets_path(self) -> Path:
        return self.config_dir / "secrets.toml"

    @property
    def theme_file(self) -> Path | None:
        if self.current is None or not self.current.theme.name:
            return None
        return theme_path(self.config_dir, self.current.theme.name)

    def mtimes(self) -> tuple[float, ...]:
        def mtime(path: Path | None) -> float:
            if path is None:
                return 0.0
            try:
                return path.stat().st_mtime
            except OSError:
                return 0.0

        return (
            mtime(self.config_path),
            mtime(self.secrets_path),
            mtime(self.theme_file),
            mtime(self.sound_folder),
        )

    @property
    def sound_folder(self) -> Path | None:
        """Watched so a clip dropped into the keypress folder is picked up."""
        if self.current is None or not self.current.keypress_sound.enabled:
            return None
        return self.config_dir / self.current.keypress_sound.folder

    def load_initial(self) -> LoadResult:
        result = load_config(self.config_dir)
        if result.ok:
            self.apply(result)
        return result

    def apply(self, result: LoadResult) -> None:
        assert result.config is not None
        self.current = with_generated_pages(result.config, self.config_dir)
        for warning in result.warnings:
            logger.warning("config: %s", warning)


class App:
    def __init__(self, config_dir: Path | None = None) -> None:
        self.config_dir = (config_dir or default_config_dir()).expanduser()
        self.store = ConfigStore(self.config_dir)
        self.runner = ActionRunner(justfile=self.config_dir / JUSTFILE_NAME, on_detach=self._on_detach)
        self.haptics = HapticsRunner()
        self.integrations: dict[str, object] = {}
        self.state_engine = None
        self._clients: set[web.StreamResponse] = set()
        self._http_session: ClientSession | None = None
        self._watch_task: asyncio.Task[None] | None = None
        self._shutdown = asyncio.Event()

    @property
    def config(self) -> Config:
        assert self.store.current is not None
        return self.store.current

    def _on_detach(self, button_id: str, process) -> None:
        if self.state_engine is None:
            return
        button = self.config.buttons.get(button_id)
        if button is not None and isinstance(button.state, TrackedCheck):
            self.state_engine.track_process(button_id, process)

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def on_startup(self, app: web.Application) -> None:
        result = self.store.load_initial()
        if not result.ok:
            for error in result.errors:
                logger.error("config: %s", error)
            raise RuntimeError("config failed to load: " + "; ".join(result.errors))
        stale_frontend = stale_frontend_files(self.config_dir, SHIPPED_FRONTEND_DIR)
        if stale_frontend:
            logger.warning(
                "frontend files differ from the shipped defaults (%s); run: pokadot update-frontend, then reopen the PWA",
                ", ".join(stale_frontend),
            )
        self._http_session = ClientSession()
        self.state_engine = StateEngine(self)
        await self.state_engine.start()
        await self._connect_integrations()
        self._watch_task = asyncio.create_task(self._watch_config())

    async def on_shutdown(self, app: web.Application) -> None:
        self._shutdown.set()

    async def on_cleanup(self, app: web.Application) -> None:
        if self._watch_task is not None:
            self._watch_task.cancel()
        if self.state_engine is not None:
            await self.state_engine.stop()
        await self._disconnect_integrations()
        await self.runner.stop_all()
        await self.haptics.stop()
        if self._http_session is not None:
            await self._http_session.close()

    async def _connect_integrations(self) -> None:
        await self._start_obs()

    async def _start_obs(self) -> None:
        config = self.config
        obs = ObsIntegration(config.obs) if config.obs is not None else None
        self.integrations["obs"] = obs
        if obs is None:
            return
        obs.subscribe_states(self.state_engine.set_state)
        self.state_engine.register_obs(obs)
        await obs.start()

    async def _stop_obs(self) -> None:
        obs = self.integrations.get("obs")
        self.integrations["obs"] = None
        if obs is not None:
            if self.state_engine is not None:
                self.state_engine.register_obs(None)
            await obs.stop()

    async def _disconnect_integrations(self) -> None:
        for integration in self.integrations.values():
            if integration is not None:
                await integration.stop()
        self.integrations.clear()

    async def _watch_config(self) -> None:
        last = self.store.mtimes()
        while True:
            await asyncio.sleep(CONFIG_POLL_SECONDS)
            current = self.store.mtimes()
            if current == last:
                continue
            last = current
            result = load_config(self.config_dir)
            if not result.ok:
                for error in result.errors:
                    logger.error("config reload rejected: %s", error)
                continue
            previous = self.store.current
            self.store.apply(result)
            if previous is None or previous.content_version != self.config.content_version:
                logger.info("config reloaded, version %s", self.config.content_version)
                self.state_engine.rebuild()
                await self._restart_integrations_if_needed(previous)
                await self.broadcast({"event": "layout", "data": {"version": self.config.content_version}})

    async def _restart_integrations_if_needed(self, previous: Config | None) -> None:
        wanted = self.config.obs
        had = previous.obs if previous is not None else None
        current = self.integrations.get("obs")
        if wanted != had or current is None:
            await self._stop_obs()
            await self._start_obs()
            return
        obs = current
        obs.watch(_obs_sources(self.config))
        obs.subscribe_states(self.state_engine.set_state)
        await obs.refresh()

    async def broadcast(self, message: dict) -> None:
        payload = f"event: {message['event']}\ndata: {_json(message['data'])}\n\n".encode("utf-8")
        for response in list(self._clients):
            try:
                await response.write(payload)
            except (ConnectionError, asyncio.CancelledError, RuntimeError):
                self._clients.discard(response)

    async def run_action(self, button: Button) -> PressResult:
        action = button.action
        if isinstance(action, NavAction):
            return PressResult(True)
        if isinstance(action, (ShellAction, JustAction)):
            return await self.runner.press(button.id, action)
        if isinstance(action, HttpAction):
            return await self.run_http(action)
        if isinstance(action, ObsAction):
            return await self.run_obs(action)
        if isinstance(action, PreferenceAction):
            return await self.apply_preference(action.set, action.to)
        return PressResult(False, "unavailable")

    def buzz(self) -> None:
        """Start the phone's motor on the press itself, not after the action answers."""
        if self.config.haptics.enabled:
            self.haptics.buzz(self.config.haptics)

    async def apply_preference(self, key, value) -> PressResult:
        if key == PREFERENCE_THEME_NAME:
            try:
                name = resolve_theme_change(self.config_dir, self.config.theme.name, key, value)
                write_theme_name(self.config_dir, name)
            except (ThemeChangeError, ConfigError):
                return PressResult(False, "failed")
        elif key in TOGGLE_PREFERENCE_SECTIONS:
            if not self._apply_toggle_preference(key, value):
                return PressResult(False, "failed")
        else:
            return PressResult(False, "failed")
        await self.reload_after_preference()
        return PressResult(True)

    def _apply_toggle_preference(self, key: str, value) -> bool:
        """Flip (or set explicitly) one [section] enabled flag in config.toml."""
        if key == PREFERENCE_KEYPRESS_SOUND_NAME:
            current = self.config.keypress_sound.enabled
        elif key == PREFERENCE_HAPTICS_NAME:
            current = self.config.haptics.enabled
        else:
            current = self.config.flavor_enabled
        if value == PREFERENCE_TOGGLE_VERB:
            target = not current
        elif isinstance(value, bool):
            target = value
        else:
            return False
        # Enabling keypress sound with no clips in the folder would make the
        # next config load fail outright, so refuse the press instead.
        if target and key == PREFERENCE_KEYPRESS_SOUND_NAME:
            folder = self.config.keypress_sound.folder or DEFAULT_KEYPRESS_SOUND_FOLDER
            if not sound_files(self.config_dir / folder):
                logger.warning("keypress sound cannot be enabled: no clips in %s", folder)
                return False
        try:
            write_section_enabled(self.config_dir, TOGGLE_PREFERENCE_SECTIONS[key], target)
        except ConfigError as error:
            logger.warning("preference %s rejected: %s", key, error)
            return False
        return True

    async def reload_after_preference(self) -> None:
        """Re-read config.toml (a theme change just rewrote it), then push the new look."""
        previous = self.store.current
        result = load_config(self.config_dir)
        if not result.ok:
            return
        self.store.apply(result)
        self.state_engine.rebuild()
        await self._restart_integrations_if_needed(previous)
        await self.broadcast({"event": "layout", "data": {"version": self.config.content_version}})
        await self.broadcast({"event": "settings", "data": self.settings_payload()})

    def settings_payload(self) -> dict:
        return {
            "theme": self.config.theme.name,
            "keypress_sound": self.config.keypress_sound.enabled,
            "haptics": self.config.haptics.enabled,
            "flavor": self.config.flavor_enabled,
        }

    def _schedule_post_press_recheck(self, button: Button) -> None:
        if self.state_engine is None or button.state is None:
            return
        delay = 0.0 if isinstance(button.state, (TrackedCheck, ObsCheck)) else None
        self.state_engine.schedule_recheck(button.id, POST_PRESS_RECHECK_DELAYS, delay)

    def state_hint(self, button: Button, result: PressResult) -> str | None:
        """Optimistic state the client may show before the real check reports (never a secret)."""
        current = "unknown"
        if self.state_engine is not None:
            current = self.state_engine.snapshot().get(button.id, "unknown")
        if not result.ok:
            return current if result.reason == "busy" else None
        if not isinstance(button.state, TrackedCheck):
            return None
        running = self.runner.is_running(button.id)
        return "on" if running else "off"

    async def run_http(self, action: HttpAction) -> PressResult:
        assert self._http_session is not None
        kwargs: dict = {"headers": action.headers, "timeout": ClientTimeout(total=action.timeout)}
        if action.json is not None:
            kwargs["json"] = action.json
        elif action.body is not None:
            kwargs["data"] = action.body
        try:
            async with self._http_session.request(action.method, action.url, **kwargs) as response:
                if 200 <= response.status < 300:
                    return PressResult(True)
                logger.warning("http action %s returned %s", action.url, response.status)
                return PressResult(False, "failed")
        except asyncio.TimeoutError:
            logger.warning("http action timed out: %s", action.url)
            return PressResult(False, "timeout")
        except Exception as error:  # noqa: BLE001
            logger.warning("http action failed: %s (%s)", action.url, type(error).__name__)
            return PressResult(False, "failed")

    async def run_obs(self, action: ObsAction) -> PressResult:
        obs = self.integrations.get("obs")
        if obs is None:
            return PressResult(False, "unavailable")
        return await obs.run_action(action)

    def status(self) -> dict:
        obs = self.integrations.get("obs")
        obs_state = "disabled" if obs is None else obs.status
        states = self.state_engine.snapshot() if self.state_engine is not None else {}
        return {
            "clients": self.client_count,
            "version": self.config.content_version,
            "obs": obs_state,
            "states": states,
        }


def _obs_sources(config: Config) -> set[str]:
    return {
        button.state.source
        for button in config.buttons.values()
        if isinstance(button.state, ObsCheck)
    }


def _json(value) -> str:
    return json.dumps(value, separators=(",", ":"))


APP_INSTANCE = web.AppKey("pokadot", App)


def build_routes(app_instance: App) -> list:
    async def api_layout(request: web.Request) -> web.Response:
        return json_response(layout_payload(app_instance.config))

    async def api_login(request: web.Request) -> web.Response:
        token = request.app[AUTH_TOKEN]
        if not matches(request.query.get("token"), token):
            raise unauthorized()
        response = web.HTTPSeeOther(location="/", headers={"Cache-Control": "no-store"})
        response.set_cookie(
            AUTH_COOKIE,
            token,
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="Strict",
            path="/",
        )
        return response

    async def api_state(request: web.Request) -> web.Response:
        return json_response(app_instance.state_engine.snapshot())

    async def api_status(request: web.Request) -> web.Response:
        return json_response(app_instance.status())

    async def api_preferences_get(request: web.Request) -> web.Response:
        return json_response(app_instance.settings_payload())

    async def api_preferences_post(request: web.Request) -> web.Response:
        require_json_content_type(request)
        try:
            body = await request.json()
        except ValueError:
            return json_response({"ok": False, "reason": "rejected"}, status=400)
        if not isinstance(body, dict) or set(body) != {"key", "value"}:
            return json_response({"ok": False, "reason": "rejected"}, status=400)
        key, value = body["key"], body["value"]
        if not isinstance(key, str) or isinstance(value, (list, dict)):
            return json_response({"ok": False, "reason": "rejected"}, status=400)
        result = await app_instance.apply_preference(key, value)
        if not result.ok:
            logger.info("preference %s rejected", key)
            return json_response({"ok": False, "reason": "rejected"}, status=400)
        logger.info("preference %s applied", key)
        return json_response({"ok": True, **app_instance.settings_payload()})

    async def api_press(request: web.Request) -> web.Response:
        require_json_content_type(request)
        button_id = request.match_info["button_id"]
        button = app_instance.config.find_button(button_id)
        if button is None:
            return json_response({"ok": False, "reason": "not_found"}, status=404)
        app_instance.buzz()
        result = await app_instance.run_action(button)
        logger.info("press %s -> %s", button_id, "ok" if result.ok else (result.reason or "failed"))
        app_instance._schedule_post_press_recheck(button)
        snapshot = app_instance.state_engine.snapshot()
        payload: dict = {"ok": result.ok}
        if not result.ok:
            payload["reason"] = result.reason or "failed"
        if button.notice and result.message:
            payload["notice"] = {"title": button.label, "message": result.message}
        hint = app_instance.state_hint(button, result)
        if hint is not None:
            payload["state"] = hint
        payload["states"] = snapshot
        return json_response(payload)

    async def api_events(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-store",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
        await response.prepare(request)
        app_instance._clients.add(response)
        try:
            snapshot = {
                "states": app_instance.state_engine.snapshot(),
                "version": app_instance.config.content_version,
            }
            await response.write(f"event: snapshot\ndata: {_json(snapshot)}\n\n".encode("utf-8"))
            while not app_instance._shutdown.is_set():
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(app_instance._shutdown.wait(), SSE_KEEPALIVE_SECONDS)
                if app_instance._shutdown.is_set():
                    break
                await response.write(b": keepalive\n\n")
        except (ConnectionError, asyncio.CancelledError, RuntimeError):
            pass
        finally:
            app_instance._clients.discard(response)
            with contextlib.suppress(Exception):
                await response.write_eof()
        return response

    routes = make_static_routes(app_instance.config_dir / "frontend", app_instance.config_dir / "assets")
    routes.extend(
        make_flavor_routes(
            lambda: app_instance.config_dir / app_instance.config.flavor_folder,
            lambda: (
                app_instance.config.flavor_enabled,
                app_instance.config.flavor_cycle_seconds,
            ),
        )
    )
    routes.extend(
        make_sound_routes(
            lambda: app_instance.config_dir / app_instance.config.keypress_sound.folder
        )
    )
    routes.extend(
        [
            web.get(LOGIN_PATH, api_login),
        web.get("/api/layout", api_layout),
            web.get("/api/state", api_state),
            web.get("/api/events", api_events),
            web.get("/api/status", api_status),
            web.get("/api/preferences", api_preferences_get),
            web.post("/api/preferences", api_preferences_post),
            web.post("/api/press/{button_id}", api_press),
        ]
    )
    return routes


def create_application(config_dir: Path | None = None, port: int | None = None) -> web.Application:
    app_instance = App(config_dir)
    resolved_port = port
    if resolved_port is None:
        result = load_config(app_instance.config_dir)
        resolved_port = result.config.port if result.ok and result.config else 8765
    token = load_token(app_instance.config_dir)
    application = web.Application(middlewares=[security_middleware], client_max_size=64 * 1024)
    application[APP_PORT] = resolved_port
    application[AUTH_TOKEN] = token
    application[APP_INSTANCE] = app_instance
    application.add_routes(build_routes(app_instance))
    application.on_startup.append(app_instance.on_startup)
    application.on_shutdown.append(app_instance.on_shutdown)
    application.on_cleanup.append(app_instance.on_cleanup)
    return application
