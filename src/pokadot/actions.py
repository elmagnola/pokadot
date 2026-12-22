"""Process action execution: shell inline or a justfile recipe.

Both flavours share the process-group semantics: process groups, timeouts,
detach, on_repeat. A just action runs `just --quiet --justfile ... --recipe`;
the recipe text lives on disk, so edits apply on the next press.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .model import JustAction, ShellAction

logger = logging.getLogger(__name__)

KILL_GRACE_SECONDS = 1.0
KILL_SIGNAL = signal.SIGTERM
MIN_INTERVAL_REASON = "busy"
JUST_BINARY = "just"
OUTPUT_LINE_LIMIT = 40
OUTPUT_CHAR_LIMIT = 2000


@dataclass(frozen=True)
class PressResult:
    ok: bool
    reason: str | None = None
    message: str | None = None


def describe(action: ShellAction | JustAction) -> str:
    """A log-safe description: never a secret, but names the command."""
    if isinstance(action, JustAction):
        return f"just recipe '{action.recipe}'"
    return action.run


def command_args(action: ShellAction | JustAction, justfile: Path) -> tuple[list[str], Path | None]:
    """The argv to spawn and the working directory for it (None: inherit)."""
    if isinstance(action, JustAction):
        argv = [
            JUST_BINARY,
            "--quiet",
            "--justfile",
            str(justfile),
            "--working-directory",
            str(justfile.parent),
            action.recipe,
            *action.args,
        ]
        return argv, justfile.parent
    return ["bash", "-c", action.run], None


def _clip(text: str) -> str:
    lines = text.splitlines()
    kept = lines[:OUTPUT_LINE_LIMIT]
    if len(lines) > len(kept):
        kept.append("...")
    return "\n".join(kept).strip()[:OUTPUT_CHAR_LIMIT]


def press_output(stdout: bytes, stderr: bytes) -> str | None:
    """What a wait-mode press printed, or None when it printed nothing.

    Only a button with `notice = true` puts this in front of the user; for every
    other button the caller drops it and keeps the log. It is the presser's own
    output, not a secret store, which is what makes showing it safe.
    """
    sections = [
        section
        for section in (
            _clip(stdout.decode("utf-8", "replace")),
            _clip(stderr.decode("utf-8", "replace")),
        )
        if section
    ]
    if not sections:
        return None
    return "\n".join(sections)


def _signal_group(process: asyncio.subprocess.Process, sig: int) -> None:
    try:
        os.killpg(os.getpgid(process.pid), sig)
    except (ProcessLookupError, PermissionError):
        pass


async def _terminate_group(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    _signal_group(process, KILL_SIGNAL)
    try:
        await asyncio.wait_for(process.wait(), KILL_GRACE_SECONDS)
    except asyncio.TimeoutError:
        _signal_group(process, signal.SIGKILL)
        await process.wait()


class ActionRunner:
    def __init__(
        self,
        justfile: Path,
        on_detach: Callable[[str, asyncio.subprocess.Process], None] | None = None,
    ) -> None:
        self._justfile = justfile
        self._detached: dict[str, asyncio.subprocess.Process] = {}
        self._reap_tasks: set[asyncio.Task[None]] = set()
        self._press_locks: dict[str, asyncio.Lock] = {}
        self._last_press: dict[str, float] = {}
        self._on_detach = on_detach

    @property
    def justfile(self) -> Path:
        return self._justfile

    @property
    def detached_processes(self) -> dict[str, asyncio.subprocess.Process]:
        return dict(self._detached)

    def is_running(self, button_id: str) -> bool:
        process = self._detached.get(button_id)
        return process is not None and process.returncode is None

    async def press(self, button_id: str, action: ShellAction | JustAction) -> PressResult:
        async with self._press_locks.setdefault(button_id, asyncio.Lock()):
            if action.min_interval > 0 and self._throttled(button_id, action.min_interval):
                return PressResult(False, MIN_INTERVAL_REASON)
            self._last_press[button_id] = time.monotonic()
            if action.mode == "detach":
                return await self._press_detached(button_id, action)
            return await self._press_wait(action)

    def _throttled(self, button_id: str, min_interval: float) -> bool:
        last = self._last_press.get(button_id)
        return last is not None and time.monotonic() - last < min_interval

    async def _spawn(
        self,
        argv: list[str],
        cwd: Path | None,
        stdout: int,
        stderr: int,
    ) -> asyncio.subprocess.Process | None:
        try:
            return await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(cwd) if cwd is not None else None,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
            )
        except FileNotFoundError:
            logger.warning("runner binary not found: %s", argv[0])
            return None

    async def _press_wait(self, action: ShellAction | JustAction) -> PressResult:
        argv, cwd = command_args(action, self._justfile)
        process = await self._spawn(
            argv,
            cwd,
            asyncio.subprocess.PIPE,
            asyncio.subprocess.PIPE,
        )
        if process is None:
            return PressResult(False, "unavailable", f"{argv[0]}: not found")
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), action.timeout)
        except asyncio.TimeoutError:
            logger.warning("action timed out after %ss: %s", action.timeout, describe(action))
            await _terminate_group(process)
            stdout, stderr = await process.communicate()
            message = press_output(stdout, stderr)
            if message is None:
                message = f"timed out after {action.timeout:g}s"
            return PressResult(False, "timeout", message)
        message = press_output(stdout, stderr)
        if process.returncode != 0:
            logger.warning(
                "action failed (exit %s): %s\n%s",
                process.returncode,
                describe(action),
                stderr.decode("utf-8", "replace").strip(),
            )
            return PressResult(False, "failed", message)
        return PressResult(True, message=message)

    async def _press_detached(self, button_id: str, action: ShellAction | JustAction) -> PressResult:
        running = self._detached.get(button_id)
        if running is not None and running.returncode is None:
            if action.on_repeat == "ignore":
                return PressResult(False, "busy")
            if action.on_repeat == "restart":
                await _terminate_group(running)
        argv, cwd = command_args(action, self._justfile)
        process = await self._spawn(
            argv,
            cwd,
            asyncio.subprocess.DEVNULL,
            asyncio.subprocess.DEVNULL,
        )
        if process is None:
            return PressResult(False, "unavailable")
        self._detached[button_id] = process
        if self._on_detach is not None:
            self._on_detach(button_id, process)
        task = asyncio.create_task(self._reap(button_id, process))
        self._reap_tasks.add(task)
        task.add_done_callback(self._reap_tasks.discard)
        return PressResult(True)

    async def _reap(self, button_id: str, process: asyncio.subprocess.Process) -> None:
        returncode = await process.wait()
        if returncode == 0:
            logger.debug("detached %s exited with %s", button_id, returncode)
        else:
            logger.info("detached %s exited with %s", button_id, returncode)
        if self._detached.get(button_id) is process:
            self._detached.pop(button_id, None)

    async def stop_all(self) -> None:
        for process in list(self._detached.values()):
            await _terminate_group(process)
        self._detached.clear()
        self._last_press.clear()
