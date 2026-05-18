"""OOP state machine — abstract State base class and six concrete states."""
from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import auto, Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .orchestrator import CookingOrchestrator


class Event(Enum):
    START        = auto()
    DONE         = auto()
    FAULT        = auto()
    RECOVERED    = auto()
    UNRECOVERABLE = auto()
    TIMEOUT      = auto()


@dataclass
class FaultContext:
    """Captured when a fault transitions to ErrorState."""
    origin_state:  str
    sensor_id:     str
    error_type:    str
    error_msg:     str = ""


class State(ABC):
    """Base for all FSM states. Subclasses override only what changes."""

    name: str = "BASE"

    async def enter(self, ctx: "CookingOrchestrator") -> None:
        """Called once when the FSM enters this state."""

    @abstractmethod
    async def execute(self, ctx: "CookingOrchestrator") -> Event:
        """Drive the state. Returns the event that triggers the next transition."""

    async def exit(self, ctx: "CookingOrchestrator") -> None:
        """Called once before the FSM leaves this state."""

    @staticmethod
    async def safe_output(ctx: "CookingOrchestrator", output_id: str, value: object) -> None:
        """Set an actuator; OSError is isolated — prevents GPIO failure cascading to FSM."""
        try:
            await ctx.hal.set_output(output_id, value)
        except OSError:
            pass


class IdleState(State):
    """Waiting for a recipe to be queued."""
    name = "IDLE"

    async def execute(self, ctx: "CookingOrchestrator") -> Event:
        await ctx.recipe_queue.get()
        return Event.START


class PortioningState(State):
    """Measure and dispense ingredients."""
    name = "PORTIONING"
    DURATION = 0.5   # seconds (shortened for demo/tests)

    async def enter(self, ctx: "CookingOrchestrator") -> None:
        await self.safe_output(ctx, "portioner", "ON")

    async def execute(self, ctx: "CookingOrchestrator") -> Event:
        await asyncio.sleep(self.DURATION)
        return Event.DONE

    async def exit(self, ctx: "CookingOrchestrator") -> None:
        await self.safe_output(ctx, "portioner", "OFF")


class HeatingState(State):
    """Heat the batch to target temperature."""
    name = "HEATING"
    TARGET_TEMP = 75.0   # °C
    TIMEOUT_S   = 10.0
    RETRY_BACKOFF = 0.2

    async def enter(self, ctx: "CookingOrchestrator") -> None:
        await self.safe_output(ctx, "heater", "ON")

    async def execute(self, ctx: "CookingOrchestrator") -> Event:
        try:
            for attempt in range(3):
                try:
                    await asyncio.wait_for(self._heat_loop(ctx), timeout=self.TIMEOUT_S)
                    return Event.DONE
                except asyncio.TimeoutError:
                    if attempt < 2:
                        await asyncio.sleep(self.RETRY_BACKOFF * (2 ** attempt))
                    else:
                        raise
        except asyncio.TimeoutError:
            ctx.fault = FaultContext("HEATING", "temperature", "HEATING_TIMEOUT")
            return Event.FAULT

    async def _heat_loop(self, ctx: "CookingOrchestrator") -> None:
        while True:
            val = await ctx.hal.read_sensor("temperature")
            if val is None:
                ctx.fault = FaultContext("HEATING", "temperature", "SENSOR_NULL")
                raise asyncio.TimeoutError   # surface as fault
            if val >= self.TARGET_TEMP:
                return
            await asyncio.sleep(0.05)

    async def exit(self, ctx: "CookingOrchestrator") -> None:
        await self.safe_output(ctx, "heater", "OFF")


class PlatingState(State):
    """Transfer cooked food to serving tray."""
    name = "PLATING"
    DURATION = 0.3

    async def enter(self, ctx: "CookingOrchestrator") -> None:
        await self.safe_output(ctx, "plater_arm", "EXTEND")

    async def execute(self, ctx: "CookingOrchestrator") -> Event:
        await asyncio.sleep(self.DURATION)
        return Event.DONE

    async def exit(self, ctx: "CookingOrchestrator") -> None:
        await self.safe_output(ctx, "plater_arm", "RETRACT")


class CleaningState(State):
    """Wash the cooking cell before next cycle."""
    name = "CLEANING"
    DURATION = 0.4

    async def enter(self, ctx: "CookingOrchestrator") -> None:
        await self.safe_output(ctx, "washer", "ON")

    async def execute(self, ctx: "CookingOrchestrator") -> Event:
        await asyncio.sleep(self.DURATION)
        return Event.DONE

    async def exit(self, ctx: "CookingOrchestrator") -> None:
        await self.safe_output(ctx, "washer", "OFF")


class ErrorState(State):
    """Fault handler — attempts recovery up to MAX_RETRIES, then halts."""
    name      = "ERROR"
    MAX_RETRIES = 3

    async def execute(self, ctx: "CookingOrchestrator") -> Event:
        for attempt in range(1, self.MAX_RETRIES + 1):
            await asyncio.sleep(0.1 * attempt)
            # Check if HAL is responsive again
            val = await ctx.hal.read_sensor("temperature")
            if val is not None:
                ctx.fault = None
                return Event.RECOVERED
        return Event.UNRECOVERABLE
