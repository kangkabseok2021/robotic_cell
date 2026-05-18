"""Hardware Abstraction Layer — IHardwareInterface ABC and MockHAL."""
from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections import defaultdict, deque
from typing import Any


class IHardwareInterface(ABC):
    """Contract for all HAL implementations (real GPIO or mock)."""

    @abstractmethod
    async def read_sensor(self, sensor_id: str) -> float | None:
        """Return latest sensor value, or None if unavailable."""

    @abstractmethod
    async def set_output(self, output_id: str, value: Any) -> None:
        """Drive an actuator output; raises OSError on hardware failure."""

    async def poll_loop(self, sensor_id: str, interval: float = 0.1) -> None:
        """Drift-compensated polling — mirrors PLC cyclic task behaviour."""
        target = time.monotonic()
        while True:
            await self.read_sensor(sensor_id)
            target += interval
            delay = target - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)


class MockHAL(IHardwareInterface):
    """Test/CI HAL — configurable scenario injection, no hardware required."""

    def __init__(self) -> None:
        # scenario: deque of values returned successively per sensor
        self._scenarios: dict[str, deque[float | None]] = defaultdict(deque)
        self._defaults: dict[str, float] = {
            "temperature": 22.0,
            "pressure":    1.0,
            "door_locked": 1.0,   # 1.0 = locked, 0.0 = unlocked
        }
        self._outputs: dict[str, Any] = {}
        self._fail_output: str | None = None   # set to raise OSError on set_output

    def set_scenario(self, sensor_id: str, values: list[float | None]) -> None:
        """Queue successive return values for read_sensor(sensor_id)."""
        self._scenarios[sensor_id].extend(values)

    def set_output_fail(self, output_id: str) -> None:
        """Make set_output(output_id) raise OSError on next call."""
        self._fail_output = output_id

    def get_output(self, output_id: str) -> Any:
        """Inspect what was last written to an actuator."""
        return self._outputs.get(output_id)

    async def read_sensor(self, sensor_id: str) -> float | None:
        if self._scenarios[sensor_id]:
            return self._scenarios[sensor_id].popleft()
        return self._defaults.get(sensor_id, 0.0)

    async def set_output(self, output_id: str, value: Any) -> None:
        if self._fail_output == output_id:
            self._fail_output = None
            raise OSError(f"GPIO write failed: {output_id}")
        self._outputs[output_id] = value
