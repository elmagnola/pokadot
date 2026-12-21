"""KDE system tray process for pokadot."""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
from pathlib import Path

from . import tray_systemd
from .config import default_config_dir, load_config
from .model import Config
from .tray_icon import load_argb_pixmap

REPO_ROOT = Path(__file__).resolve().parents[2]
ICON_DIR = REPO_ROOT / "frontend" / "icons"
ICON_FILES = ("icon-48.png", "icon-32.png")
SERVICE_NAME = "org.kde.StatusNotifierItem-{pid}-1"
CONFIG_POLL_SECONDS = 1
STATE_POLL_SECONDS = 2
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

log = logging.getLogger("pokadot.tray")


class TrayApp:
    def __init__(self, config_dir: Path, config: Config, bus, loop, tray_dbus_module) -> None:
        self.config_dir = config_dir
        self.config = config
        self.bus = bus
        self.loop = loop
        self.tray_dbus = tray_dbus_module
        self.glib = tray_dbus_module.GLib
        self.port = config.port
        self.enabled = config.tray_enabled
        self.core_on = False
        self.toggling = False
        self.service_name = SERVICE_NAME.format(pid=os.getpid())
        self._config_mtime = self._config_stamp()
        self._sources: list[int] = []
        self.bus_name = tray_dbus_module.own_name(bus, self.service_name)
        self.item = None
        self.menu = None
        self.registrar = None

    def start(self) -> None:
        if self.enabled:
            self.core_on = tray_systemd.core_units_on()
        pixmaps = self.tray_dbus.icon_pixmaps(self._load_pixmaps())
        status = "Active" if self.enabled else "Passive"
        self.item = self.tray_dbus.StatusNotifierItem(
            self.bus, self.service_name, pixmaps, self, status
        )
        self.menu = self.tray_dbus.DbusMenu(self.bus, self)
        self.registrar = self.tray_dbus.StatusNotifierRegistrar(self.bus, self.service_name)
        self.registrar.start()
        self._sources.append(
            self.glib.timeout_add_seconds(CONFIG_POLL_SECONDS, self._poll_config)
        )
        self._sources.append(
            self.glib.timeout_add_seconds(STATE_POLL_SECONDS, self._poll_state)
        )
        try:
            from gi.repository import GLibUnix

            signal_add = GLibUnix.signal_add
        except (ImportError, ValueError):
            signal_add = self.glib.unix_signal_add
        for number in (signal.SIGINT, signal.SIGTERM):
            self._sources.append(
                signal_add(self.glib.PRIORITY_DEFAULT, number, self._on_signal)
            )
        if not self.enabled:
            log.info("tray is hidden because [tray] enabled is false")

    def stop(self) -> None:
        for source in self._sources:
            self.glib.source_remove(source)
        self._sources.clear()

    def _load_pixmaps(self) -> list[tuple[int, int, bytes]]:
        pixmaps: list[tuple[int, int, bytes]] = []
        for name in ICON_FILES:
            loaded = load_argb_pixmap(ICON_DIR / name)
            if loaded is not None:
                pixmaps.append(loaded)
        if not pixmaps:
            log.warning("no tray icon could be loaded from %s", ICON_DIR)
        return pixmaps

    def _config_stamp(self) -> int | None:
        try:
            return (self.config_dir / "config.toml").stat().st_mtime_ns
        except OSError:
            return None

    def _poll_config(self) -> bool:
        stamp = self._config_stamp()
        if stamp == self._config_mtime:
            return True
        self._config_mtime = stamp
        result = load_config(self.config_dir)
        if not result.ok:
            for error in result.errors:
                log.error("config: %s", error)
            return True
        assert result.config is not None
        self.config = result.config
        self._apply_config()
        return True

    def _apply_config(self) -> None:
        was_enabled = self.enabled
        old_port = self.port
        self.enabled = self.config.tray_enabled
        self.port = self.config.port
        if self.item is not None:
            self.item.set_status("Active" if self.enabled else "Passive")
            if self.port != old_port:
                self.item.NewToolTip()
        if self.enabled and not was_enabled:
            self.core_on = tray_systemd.core_units_on()
        if self.menu is not None:
            self.menu.refresh()

    def _poll_state(self) -> bool:
        if not self.enabled or self.toggling:
            return True
        current = tray_systemd.core_units_on()
        if current != self.core_on:
            self.core_on = current
            if self.menu is not None:
                self.menu.refresh()
        return True

    def is_core_on(self) -> bool:
        return self.core_on

    def is_toggling(self) -> bool:
        return self.toggling

    def toggle_core_units(self) -> None:
        if self.toggling:
            return
        self.toggling = True
        if self.menu is not None:
            self.menu.refresh()
        target = not self.core_on
        thread = threading.Thread(target=self._toggle_worker, args=(target,), daemon=True)
        thread.start()

    def _toggle_worker(self, target: bool) -> None:
        changed = tray_systemd.set_core_units(target)
        if not changed:
            log.warning("could not turn pokadot services %s", "on" if target else "off")
        current = tray_systemd.core_units_on()
        self.glib.idle_add(self._toggle_finished, current)

    def _toggle_finished(self, current: bool) -> bool:
        self.toggling = False
        self.core_on = current
        if self.menu is not None:
            self.menu.refresh()
        return False

    def open_deck(self) -> None:
        tray_systemd.open_target(f"http://localhost:{self.port}")

    def open_config(self) -> None:
        tray_systemd.open_target(str(self.config_dir / "config.toml"))

    def exit_tray(self) -> None:
        self.glib.idle_add(self.loop.quit)

    def _on_signal(self) -> bool:
        self.loop.quit()
        return True


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pokadot-tray")
    parser.add_argument("--config-dir", type=Path, default=None)
    parser.add_argument("--log-level", default="INFO")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    logging.basicConfig(
        level=args.log_level.upper(), format=LOG_FORMAT, stream=sys.stderr
    )
    config_dir = (args.config_dir or default_config_dir()).expanduser()
    result = load_config(config_dir)
    if not result.ok:
        for error in result.errors:
            log.error("config: %s", error)
        return 2
    assert result.config is not None
    try:
        from . import tray_dbus
    except (ImportError, ValueError) as error:
        log.error("the tray needs python-dbus and python-gobject: %s", error)
        return 0
    try:
        bus = tray_dbus.connect_session_bus()
    except Exception as error:
        log.error("cannot connect to the D-Bus session bus: %s", error)
        return 2
    glib = tray_dbus.GLib
    loop = glib.MainLoop()
    try:
        app = TrayApp(config_dir, result.config, bus, loop, tray_dbus)
        app.start()
    except Exception as error:
        log.error("cannot start the tray: %s", error)
        return 1
    log.info("pokadot tray running (enabled=%s)", app.enabled)
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    finally:
        app.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
