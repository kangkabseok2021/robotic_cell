"""CookingOrchestrator — asyncio FSM driver with safety monitor."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import NamedTuple

from .hal import IHardwareInterface
from .states import (
    CleaningState, ErrorState, Event, FaultContext,
    HeatingState, IdleState, PlatingState, PortioningState, State,
)

TEMP_LIMIT   = 95.0   # °C — safety cutoff
PRESS_LIMIT  = 6.0    # bar — safety cutoff
POLL_INTERVAL = 0.1   # seconds


class Recipe(NamedTuple):
    name:      str
    timeout_s: float = 60.0


TRANSITIONS: dict[tuple[str, Event], type[State]] = {
    ("IDLE",       Event.START):         PortioningState,
    ("PORTIONING", Event.DONE):          HeatingState,
    ("PORTIONING", Event.FAULT):         ErrorState,
    ("HEATING",    Event.DONE):          PlatingState,
    ("HEATING",    Event.FAULT):         ErrorState,
    ("PLATING",    Event.DONE):          CleaningState,
    ("PLATING",    Event.FAULT):         ErrorState,
    ("CLEANING",   Event.DONE):          IdleState,
    ("CLEANING",   Event.FAULT):         ErrorState,
    ("ERROR",      Event.RECOVERED):     IdleState,
    ("ERROR",      Event.UNRECOVERABLE): ErrorState,
}


class CookingOrchestrator:
    """Drives the cooking-cell FSM; monitors safety sensors concurrently."""

    def __init__(self, hal: IHardwareInterface) -> None:
        self.hal          = hal
        self.recipe_queue: asyncio.Queue[Recipe] = asyncio.Queue()
        self.fault:        FaultContext | None = None
        self._state:       State = IdleState()
        self._running      = False
        self._transitions:  list[tuple[str, str, str]] = []  # (from, to, event)

    @property
    def state_name(self) -> str:
        return self._state.name

    async def enqueue(self, recipe: Recipe) -> None:
        """Push a recipe onto the FIFO queue (called by REST API)."""
        await self.recipe_queue.put(recipe)

    async def run(self) -> None:
        """Start the FSM and safety monitor as concurrent asyncio tasks."""
        self._running = True
        async with asyncio.TaskGroup() as tg:
            tg.create_task(self._run_fsm(),        name="fsm")
            tg.create_task(self._monitor_safety(), name="safety")

    def stop(self) -> None:
        self._running = False

    async def _transition(self, event: Event) -> None:
        key = (self._state.name, event)
        next_cls = TRANSITIONS.get(key)
        if next_cls is None:
            return
        from_name = self._state.name
        await self._state.exit(self)
        self._state = next_cls()
        self._transitions.append((from_name, self._state.name, event.name))
        await self._state.enter(self)

    async def _run_fsm(self) -> None:
        await self._state.enter(self)
        while self._running:
            event = await self._state.execute(self)
            await self._transition(event)

    async def _monitor_safety(self) -> None:
        """Concurrent safety watchdog — never blocks the FSM loop."""
        target = time.monotonic()
        while self._running:
            temp  = await self.hal.read_sensor("temperature")
            press = await self.hal.read_sensor("pressure")
            door  = await self.hal.read_sensor("door_locked")

            if (temp  is not None and temp  > TEMP_LIMIT) or \
               (press is not None and press > PRESS_LIMIT) or \
               (door  is not None and door  < 0.5 and self._state.name != "IDLE"):
                self.fault = FaultContext(
                    self._state.name, "safety_monitor", "THRESHOLD_BREACH"
                )
                await self._transition(Event.FAULT)

            target += POLL_INTERVAL
            delay = target - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
