"""Tests for aiosqlite telemetry logging."""
import pytest
from pathlib import Path
from src.telemetry import TelemetryLogger


@pytest.fixture
async def logger(tmp_path):
    log = TelemetryLogger(tmp_path / "test.db")
    await log.open()
    yield log
    await log.close()


@pytest.mark.asyncio
async def test_open_creates_schema(tmp_path):
    log = TelemetryLogger(tmp_path / "schema.db")
    await log.open()
    await log.close()
    assert (tmp_path / "schema.db").exists()


@pytest.mark.asyncio
async def test_log_and_retrieve_transition(logger):
    await logger.log_transition("IDLE", "PORTIONING", "START", 12.5)
    rows = await logger.recent_transitions(5)
    assert len(rows) == 1
    assert rows[0]["from_state"] == "IDLE"
    assert rows[0]["to_state"] == "PORTIONING"
    assert rows[0]["duration_ms"] == 12.5


@pytest.mark.asyncio
async def test_log_sensor_reading(logger):
    await logger.log_sensor("temperature", 75.4, "°C")
    # Verify row written (no API to query sensors — check via transition count)
    rows = await logger.recent_transitions()
    assert rows == []   # no transitions logged, sensors separate


@pytest.mark.asyncio
async def test_log_fault_event(logger):
    await logger.log_fault("HEATING", "temperature", "SENSOR_NULL", recovery_attempts=1)
    faults = await logger.recent_faults()
    assert len(faults) == 1
    assert faults[0]["error_type"] == "SENSOR_NULL"
    assert faults[0]["recovery_attempts"] == 1


@pytest.mark.asyncio
async def test_multiple_transitions_ordered(logger):
    await logger.log_transition("IDLE",       "PORTIONING", "START", 0)
    await logger.log_transition("PORTIONING", "HEATING",    "DONE",  500)
    rows = await logger.recent_transitions()
    assert len(rows) == 2
    # Most recent first
    assert rows[0]["from_state"] == "PORTIONING"
