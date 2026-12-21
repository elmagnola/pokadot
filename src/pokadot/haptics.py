"""Optional keypress haptics: buzz the phone's motor over adb on a press.

Firefox for Android has no working Vibration API (the binding sits behind
`dom.vibrator.enabled`, false by default, and the Android permission path never
grants it), so the page cannot vibrate the phone. The phone is already attached
over adb for the tunnel, and Android 12+ exposes `cmd vibrator_manager` there,
so the server fires one vibration beside the press.

Two details are load-bearing. The service is `vibrator_manager`, not `vibrator`
(`SystemServer` publishes nothing under the old name since Android 12), and the
command is left to wait out the vibration: the `-B` background flag only exists
from Android 13, and on 12 an unknown flag leaves `nextEffect()` with an empty
composition, so the press would look successful and stay silent. Waiting costs
nothing here because the process is spawned detached and reaped in the
background. `-f` bypasses silent, Do Not Disturb and the phone's haptic sliders.

When `serial` is empty and the direct call fails with more than one transport
attached, one serial is resolved (Wi-Fi first, then USB, as `scripts/tunnel.sh`
does) and the call is retried once.

The cue is gated on both `[keypress-sound] enabled` and `[haptics] enabled`, so
one switch turns the whole keypress feedback off.
"""

from __future__ import annotations

import asyncio
import logging

from .model import Config, Haptics

logger = logging.getLogger(__name__)

ADB_BINARY = "adb"
HAPTICS_TIMEOUT_SECONDS = 5
MULTI_DEVICE_ERROR = "more than one device/emulator"


def haptics_enabled(config: Config) -> bool:
    return config.keypress_sound.enabled and config.haptics.enabled


def vibrate_args(settings: Haptics, serial: str | None = None) -> list[str]:
    chosen = settings.serial if serial is None else serial
    argv = [ADB_BINARY]
    if chosen:
        argv += ["-s", chosen]
    argv += ["shell", "cmd", "vibrator_manager", "synced"]
    if settings.bypass_settings:
        argv.append("-f")
    argv += ["oneshot", str(settings.duration_ms)]
    return argv


def pick_serial(output: str) -> str | None:
    wired: list[str] = []
    wireless: list[str] = []
    for line in output.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 2 or fields[1] != "device":
            continue
        (wireless if ":" in fields[0] else wired).append(fields[0])
    if wireless:
        return wireless[0]
    if wired:
        return wired[0]
    return None


async def _run_adb(argv: list[str]) -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), HAPTICS_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise
    return (
        process.returncode,
        stdout.decode("utf-8", "replace"),
        stderr.decode("utf-8", "replace").strip(),
    )


async def _pick_serial() -> str | None:
    _, stdout, _ = await _run_adb([ADB_BINARY, "devices"])
    return pick_serial(stdout)


async def vibrate(settings: Haptics) -> tuple[bool, str]:
    try:
        argv = vibrate_args(settings)
        returncode, _, stderr = await _run_adb(argv)
        if returncode != 0 and not settings.serial and MULTI_DEVICE_ERROR in stderr:
            serial = await _pick_serial()
            if serial:
                argv = vibrate_args(settings, serial=serial)
                returncode, _, stderr = await _run_adb(argv)
    except FileNotFoundError:
        return False, f"{ADB_BINARY}: not found; haptics need the adb client"
    except asyncio.TimeoutError:
        return False, f"adb vibrate timed out after {HAPTICS_TIMEOUT_SECONDS}s"
    if returncode != 0:
        return False, f"adb vibrate failed ({' '.join(argv)}): {stderr or f'exit {returncode}'}"
    return True, "ok"


class HapticsRunner:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[None]] = set()
        self._failing = False

    def buzz(self, settings: Haptics) -> None:
        task = asyncio.create_task(self._run(settings))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, settings: Haptics) -> None:
        ok, detail = await vibrate(settings)
        if ok:
            self._failing = False
            return
        logger.log(logging.DEBUG if self._failing else logging.WARNING, "%s", detail)
        self._failing = True

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()
