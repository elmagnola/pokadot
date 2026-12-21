"""systemctl and desktop helpers used by the tray process."""

from __future__ import annotations

import logging
import shutil
import subprocess

CORE_UNITS = ("pokadot.service", "pokadot-tunnel.service")
SYSTEMCTL_TIMEOUT_SECONDS = 4.0
TOGGLE_TIMEOUT_SECONDS = 30.0

log = logging.getLogger("pokadot.tray")


def _systemctl(arguments: list[str], timeout: float = SYSTEMCTL_TIMEOUT_SECONDS) -> bool:
    try:
        result = subprocess.run(
            ["systemctl", "--user", *arguments],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as error:
        log.warning("systemctl --user %s failed: %s", " ".join(arguments), error)
        return False


def unit_on(unit: str) -> bool:
    return _systemctl(["is-enabled", "--quiet", unit]) and _systemctl(["is-active", "--quiet", unit])


def core_units_on() -> bool:
    return all(unit_on(unit) for unit in CORE_UNITS)


def set_core_units(on: bool) -> bool:
    action = "enable" if on else "disable"
    return _systemctl([action, "--now", *CORE_UNITS], timeout=TOGGLE_TIMEOUT_SECONDS)


def _spawn(command: list[str]) -> bool:
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError as error:
        log.warning("cannot run %s: %s", command[0], error)
        return False


def open_target(target: str) -> bool:
    """Open a URL or file with the desktop's default application.

    Same mechanism as the deck's Edit Files keys (`xdg-open`), so config.toml
    opens in the user's configured handler instead of a terminal editor that
    cannot run without a tty.
    """
    opener = shutil.which("xdg-open")
    if opener is None:
        log.warning("xdg-open is not available; cannot open %s", target)
        return False
    return _spawn([opener, target])
