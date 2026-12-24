"""State engine: polling checks, dedupe, change-only SSE pushes, OBS-fed states."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import TYPE_CHECKING

from .actions import command_args
from .model import Button, CommandCheck, JustAction, JustCheck, ObsCheck, ProcessCheck, TrackedCheck

if TYPE_CHECKING:
    from .server import App

logger = logging.getLogger(__name__)

CHECK_TIMEOUT_DEFAULT = 2.0
LOOP_TICK_SECONDS = 0.25
DEFAULT_INTERVAL = 1.0
MIN_EVALUATION_SECONDS = 0.05

State = str
ON, OFF, UNKNOWN = "on", "off", "unknown"


class Poller:
    def __init__(self, check: ProcessCheck | CommandCheck) -> None:
        self.check = check
        self.interval = getattr(check, "interval", DEFAULT_INTERVAL)
        self.last_run = 0.0

    def due(self, now: float) -> bool:
        return now - self.last_run >= self.interval


class StateEngine:
    def __init__(self, app: App) -> None:
        self.app = app
        self.states: dict[str, State] = {}
        self.pollers: list[Poller] = []
        self.poller_index: dict[int, Poller] = {}
        self.buttons: dict[str, Button] = {}
        self.tracked: dict[str, asyncio.subprocess.Process] = {}
        self.obs_values: dict[str, State] = {}
        self.obs_buttons_by_source: dict[str, set[str]] = {}
        self.obs_available = False
        self._task: asyncio.Task[None] | None = None
        self._recheck_tasks: set[asyncio.Task[None]] = set()
        self._recheck_sequences: dict[str, int] = {}

    def register_obs(self, integration) -> None:
        self.obs_available = integration is not None
        if integration is not None:
            integration.watch(list(self.obs_buttons_by_source))

    def rebuild(self) -> None:
        self.buttons = self.app.config.buttons
        self.pollers = []
        self.poller_index = {}
        self.obs_buttons_by_source = {}
        seen: dict[frozenset, Poller] = {}
        for button in self.buttons.values():
            check = button.state
            if isinstance(check, (ProcessCheck, CommandCheck, JustCheck)):
                key = frozenset(check.__dict__.items())
                poller = seen.get(key)
                if poller is None:
                    poller = Poller(check)
                    seen[key] = poller
                    self.pollers.append(poller)
                self.poller_index[id(check)] = poller
            elif isinstance(check, ObsCheck):
                self.obs_buttons_by_source.setdefault(check.source, set()).add(button.id)
        obs = self.app.integrations.get("obs")
        if obs is not None:
            obs.watch(list(self.obs_buttons_by_source))
        self._prune()

    def _prune(self) -> None:
        for button_id in list(self.states):
            if button_id not in self.buttons:
                self.states.pop(button_id, None)
        for button_id in list(self.tracked):
            if button_id not in self.buttons:
                self.tracked.pop(button_id, None)

    async def start(self) -> None:
        self.rebuild()
        await self._initial_states()
        self._task = asyncio.create_task(self._loop())

    async def _initial_states(self) -> None:
        await self._evaluate_pollers(force=True)
        for button in self.buttons.values():
            if isinstance(button.state, TrackedCheck):
                process = self.app.runner.detached_processes.get(button.id)
                if process is not None:
                    self.tracked[button.id] = process
                alive = process is not None and _group_alive(process)
                self._set(button.id, ON if alive else OFF)
            elif isinstance(button.state, ObsCheck):
                self._set(button.id, self.obs_values.get(button.state.source, UNKNOWN))

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        for task in list(self._recheck_tasks):
            task.cancel()

    def track_process(self, button_id: str, process: asyncio.subprocess.Process) -> None:
        self.tracked[button_id] = process
        self._set(button_id, ON)

    def snapshot(self) -> dict[str, State]:
        """Only stateful buttons carry a state; a stateless key has none at all."""
        return {
            button_id: self.states.get(button_id, UNKNOWN)
            for button_id, button in self.buttons.items()
            if button.state is not None
        }

    def _set(self, button_id: str, state: State) -> None:
        if self.states.get(button_id) == state:
            return
        self.states[button_id] = state
        if button_id in self.buttons:
            asyncio.create_task(self.app.broadcast({"event": "state", "data": {"id": button_id, "state": state}}))

    def set_state(self, button_id: str, state: State) -> None:
        """Receive a state push: an `obs` source name, or a button id."""
        if button_id in self.obs_buttons_by_source:
            self.set_obs_source_state(button_id, state)
            return
        button = self.buttons.get(button_id)
        if button is not None and isinstance(button.state, ObsCheck):
            self.set_obs_source_state(button.state.source, state)
            return
        if button_id in self.buttons:
            self._set(button_id, state)

    def set_obs_source_state(self, source: str, state: State) -> None:
        self.obs_values[source] = state
        for button_id in self.obs_buttons_by_source.get(source, ()):
            self._set(button_id, state)

    def schedule_recheck(
        self, button_id: str, delays: tuple[float, ...], floor: float | None = None
    ) -> None:
        """Delays are seconds from now. A run supersedes older runs with the same `floor`."""
        button = self.buttons.get(button_id)
        if button is None or button.state is None:
            return
        task = asyncio.create_task(self._recheck(button_id, delays, floor))
        self._recheck_tasks.add(task)
        task.add_done_callback(self._recheck_tasks.discard)

    async def _recheck(self, button_id: str, delays: tuple[float, ...], floor: float | None) -> None:
        if floor is not None:
            self._recheck_sequences[button_id] = self._recheck_sequences.get(button_id, 0) + 1
        sequence = self._recheck_sequences.get(button_id)
        previous = 0.0
        for delay in delays:
            await asyncio.sleep(max(0.0, delay - previous))
            previous = delay
            await self.recheck_now(button_id, floor, sequence)
            if floor is not None:
                poller = self.poller_for(button_id)
                if poller is not None:
                    poller.last_run = time.monotonic()

    async def recheck_now(self, button_id: str, floor: float | None = None, sequence: int | None = None) -> None:
        if floor is not None and self._recheck_sequences.get(button_id) != sequence:
            return
        button = self.buttons.get(button_id)
        if button is None:
            return
        poller = self.poller_for(button_id)
        if poller is not None:
            poller.last_run = time.monotonic()
            state = await self._evaluate(poller, self._evaluation_budget(poller, [poller]))
            # Buttons sharing a check must move together; updating only the
            # pressed id would leave its siblings stale until the next poll.
            for shared_id in self._buttons_for(poller):
                self._set(shared_id, state)
        if isinstance(button.state, TrackedCheck):
            process = self.app.runner.detached_processes.get(button_id) or self.tracked.get(button_id)
            if process is None:
                self.tracked.pop(button_id, None)
                self._set(button_id, OFF)
                return
            self.tracked[button_id] = process
            self._set(button_id, ON if _group_alive(process) else OFF)

    def poller_for(self, button_id: str) -> Poller | None:
        button = self.buttons.get(button_id)
        if button is None:
            return None
        return self.poller_index.get(id(button.state))

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(LOOP_TICK_SECONDS)
            await self._evaluate_pollers()
            self._check_tracked()

    def _check_tracked(self) -> None:
        for button_id, process in list(self.tracked.items()):
            alive = _group_alive(process)
            self._set(button_id, ON if alive else OFF)
            if not alive:
                self.tracked.pop(button_id, None)

    async def _evaluate_pollers(self, force: bool = False) -> None:
        now = time.monotonic()
        targets = [poller for poller in self.pollers if force or poller.due(now)]
        for poller in targets:
            poller.last_run = now
        if not targets:
            return
        results = await asyncio.gather(*(
            self._evaluate(p, self._evaluation_budget(p, targets)) for p in targets
        ))
        for poller, state in zip(targets, results):
            for button_id in self._buttons_for(poller):
                self._set(button_id, state)

    def _buttons_for(self, poller: Poller) -> list[str]:
        return [
            button.id
            for button in self.buttons.values()
            if self.poller_index.get(id(button.state)) is poller
        ]

    @staticmethod
    def _evaluation_budget(poller: Poller, batch: list[Poller]) -> float:
        budget = StateEngine._timeout_for(poller.check)
        if len(batch) > 1:
            budget = min(budget, float(batch[0].interval))
        return max(budget, MIN_EVALUATION_SECONDS)

    async def _evaluate(self, poller: Poller, budget: float | None = None) -> State:
        timeout = self._timeout_for(poller.check) if budget is None else budget
        try:
            return await asyncio.wait_for(self._run_check(poller.check), timeout)
        except asyncio.TimeoutError:
            logger.warning("check timed out: %s", poller.check.check)
            return UNKNOWN
        except Exception as error:  # noqa: BLE001
            logger.warning("check error %s: %s", poller.check.check, type(error).__name__)
            return UNKNOWN

    @staticmethod
    def _timeout_for(check) -> float:
        return getattr(check, "timeout", CHECK_TIMEOUT_DEFAULT)

    async def _run_check(self, check: ProcessCheck | CommandCheck | JustCheck) -> State:
        if isinstance(check, ProcessCheck):
            args = ["pgrep", "-x" if check.name else "-f", check.name or check.pattern]
        elif isinstance(check, JustCheck):
            argv, _ = command_args(
                JustAction(recipe=check.recipe), self.app.runner.justfile
            )
            args = argv
        else:
            args = ["bash", "-c", check.run]
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
        returncode = await process.wait()
        return ON if returncode == 0 else OFF


def _group_alive(process: asyncio.subprocess.Process) -> bool:
    """Actions run with start_new_session, so the leader PID is the process group."""
    try:
        os.killpg(process.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
