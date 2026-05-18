"""Tests for MockHAL scenario injection and output tracking."""
import pytest
from src.hal import MockHAL


@pytest.mark.asyncio
async def test_default_sensor_returns_value():
    hal = MockHAL()
    val = await hal.read_sensor("temperature")
    assert val == 22.0


@pytest.mark.asyncio
async def test_scenario_returns_successive_values():
    hal = MockHAL()
    hal.set_scenario("temperature", [30.0, 50.0, 75.0])
    assert await hal.read_sensor("temperature") == 30.0
    assert await hal.read_sensor("temperature") == 50.0
    assert await hal.read_sensor("temperature") == 75.0


@pytest.mark.asyncio
async def test_scenario_none_injection():
    hal = MockHAL()
    hal.set_scenario("temperature", [None])
    assert await hal.read_sensor("temperature") is None


@pytest.mark.asyncio
async def test_set_output_stores_value():
    hal = MockHAL()
    await hal.set_output("heater", "ON")
    assert hal.get_output("heater") == "ON"


@pytest.mark.asyncio
async def test_output_fail_raises_oserror():
    hal = MockHAL()
    hal.set_output_fail("heater")
    with pytest.raises(OSError):
        await hal.set_output("heater", "ON")


@pytest.mark.asyncio
async def test_output_fail_only_fires_once():
    hal = MockHAL()
    hal.set_output_fail("heater")
    with pytest.raises(OSError):
        await hal.set_output("heater", "ON")
    # Second call should succeed
    await hal.set_output("heater", "ON")
    assert hal.get_output("heater") == "ON"


@pytest.mark.asyncio
async def test_scenario_exhausted_falls_back_to_default():
    hal = MockHAL()
    hal.set_scenario("temperature", [99.0])
    assert await hal.read_sensor("temperature") == 99.0
    assert await hal.read_sensor("temperature") == 22.0  # default
