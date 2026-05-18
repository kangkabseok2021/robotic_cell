"""Tests for FSM state transitions and guard conditions."""
import asyncio
import pytest
from src.hal import MockHAL
from src.orchestrator import CookingOrchestrator, Recipe
from src.states import Event


async def _run_to(orch: CookingOrchestrator, target_state: str, timeout: float = 5.0) -> None:
    """Drive the orchestrator until it reaches target_state."""
    deadline = asyncio.get_event_loop().time() + timeout
    while orch.state_name != target_state:
        if asyncio.get_event_loop().time() > deadline:
            raise TimeoutError(f"Never reached {target_state}, stuck in {orch.state_name}")
        await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_starts_in_idle():
    hal = MockHAL()
    orch = CookingOrchestrator(hal)
    assert orch.state_name == "IDLE"


@pytest.mark.asyncio
async def test_idle_to_portioning_on_recipe():
    hal = MockHAL()
    orch = CookingOrchestrator(hal)
    await orch.enqueue(Recipe("burger"))

    task = asyncio.create_task(orch.run())
    await _run_to(orch, "PORTIONING")
    orch.stop()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_full_happy_path():
    hal = MockHAL()
    hal.set_scenario("temperature", [80.0] * 100)
    orch = CookingOrchestrator(hal)
    await orch.enqueue(Recipe("pasta"))

    task = asyncio.create_task(orch.run())
    # Wait for CLEANING to ensure the full cycle ran (avoids matching initial IDLE)
    await _run_to(orch, "CLEANING", timeout=10.0)
    await _run_to(orch, "IDLE", timeout=5.0)
    orch.stop()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    to_states = [t[1] for t in orch._transitions]
    assert "PORTIONING" in to_states
    assert "HEATING" in to_states
    assert "PLATING" in to_states
    assert "CLEANING" in to_states
    assert "IDLE" in to_states


@pytest.mark.asyncio
async def test_sensor_null_causes_fault():
    hal = MockHAL()
    # Temperature reads None — triggers SENSOR_NULL fault
    hal.set_scenario("temperature", [None] * 30)
    orch = CookingOrchestrator(hal)
    await orch.enqueue(Recipe("soup"))

    task = asyncio.create_task(orch.run())
    await _run_to(orch, "ERROR", timeout=10.0)
    orch.stop()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert orch.fault is not None


@pytest.mark.asyncio
async def test_heating_timeout_causes_error_state():
    hal = MockHAL()
    # Temperature never reaches target (stays at 20°C)
    orch = CookingOrchestrator(hal)
    original_timeout = 10.0
    from src.states import HeatingState
    HeatingState.TIMEOUT_S = 0.3   # Very short for test
    await orch.enqueue(Recipe("steak"))

    task = asyncio.create_task(orch.run())
    await _run_to(orch, "ERROR", timeout=10.0)
    orch.stop()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert orch.fault is not None
    assert orch.fault.error_type == "HEATING_TIMEOUT"
    HeatingState.TIMEOUT_S = original_timeout


@pytest.mark.asyncio
async def test_error_state_recovers_to_idle():
    hal = MockHAL()
    from src.states import HeatingState
    HeatingState.TIMEOUT_S = 0.1
    # After fault, sensor returns valid values for recovery
    hal.set_scenario("temperature", [None] * 5 + [25.0] * 20)
    orch = CookingOrchestrator(hal)
    await orch.enqueue(Recipe("recover_test"))

    task = asyncio.create_task(orch.run())
    await _run_to(orch, "ERROR", timeout=5.0)
    await _run_to(orch, "IDLE", timeout=5.0)
    orch.stop()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    HeatingState.TIMEOUT_S = 10.0


@pytest.mark.asyncio
async def test_safety_monitor_triggers_on_overtemp():
    hal = MockHAL()
    # Safety monitor sees temperature > TEMP_LIMIT
    hal.set_scenario("temperature", [22.0] * 3 + [99.0] * 20)
    orch = CookingOrchestrator(hal)
    await orch.enqueue(Recipe("overtemp"))

    task = asyncio.create_task(orch.run())
    await _run_to(orch, "ERROR", timeout=5.0)
    orch.stop()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert orch.fault is not None


@pytest.mark.asyncio
async def test_gpio_write_fail_isolated():
    hal = MockHAL()
    hal.set_scenario("temperature", [80.0] * 50)
    # Heater output fails — should not cascade to FSM crash
    hal.set_output_fail("heater")
    orch = CookingOrchestrator(hal)
    await orch.enqueue(Recipe("gpio_fail"))

    task = asyncio.create_task(orch.run())
    # Orchestrator should reach PLATING despite heater write failure
    try:
        await asyncio.wait_for(_run_to(orch, "PLATING"), timeout=5.0)
        reached = True
    except (TimeoutError, asyncio.TimeoutError):
        reached = False
    orch.stop()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    # GPIO write fail should be isolated — FSM continues
    assert reached or orch.state_name in ("PLATING", "CLEANING", "IDLE")
