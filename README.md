# Robotic Cell Orchestration Engine

A fault-tolerant Python asyncio daemon that controls a simulated multi-step robotic cooking cell. The system demonstrates industrial automation patterns applied in software: a strict OOP state machine, concurrent safety monitoring without blocking the control loop, GPIO-abstracted hardware access, async SQLite telemetry, and Level-3 incident triage methodology.

---

## Concept

A robotic cooking cell runs a fixed sequence of operations — Portioning → Heating → Plating → Cleaning — before returning to Idle to accept the next recipe. The challenge is handling faults mid-cycle without losing the cell to an unrecoverable state. This project proves three things:

1. **Concurrency without deadlocks** — `run_fsm()` and `monitor_safety()` run as independent asyncio tasks sharing no locks
2. **Hardware isolation** — GPIO write failures are caught at the HAL boundary and do not cascade to the FSM
3. **Triage-ready telemetry** — every state transition and sensor reading is persisted to SQLite so faults can be replayed

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│  FastAPI REST API  (IT side)                            │
│  POST /api/enqueue   GET /api/status                    │
│  GET /api/logs/transitions   GET /api/logs/faults       │
└───────────────────┬─────────────────────────────────────┘
                    │  asyncio.Queue[Recipe]
┌───────────────────▼─────────────────────────────────────┐
│  CookingOrchestrator                                    │
│  ┌──────────────────┐   ┌──────────────────────────┐   │
│  │ run_fsm()        │   │ monitor_safety()          │   │
│  │ asyncio Task     │   │ asyncio Task  100ms poll  │   │
│  │                  │   │ temp / pressure / door    │   │
│  │ State.execute()  │   │ → emit FAULT on breach    │   │
│  └──────────────────┘   └──────────────────────────┘   │
└───────────────────┬─────────────────────────────────────┘
                    │  IHardwareInterface
┌───────────────────▼─────────────────────────────────────┐
│  HAL Layer  (OT side)                                   │
│  MockHAL (CI/tests)   RpiHAL (real GPIO — drop-in swap) │
│  read_sensor()  set_output()  poll_loop()               │
└─────────────────────────────────────────────────────────┘
                    │
┌───────────────────▼─────────────────────────────────────┐
│  TelemetryLogger  (aiosqlite)                           │
│  state_transitions  sensor_readings  fault_events       │
└─────────────────────────────────────────────────────────┘
```

---

## State Machine

```
                    ┌──────────┐
             ┌─────►│   IDLE   │◄──────────────────┐
             │      └────┬─────┘                   │
             │      START│(recipe dequeued)         │RECOVERED
             │      ┌────▼──────────┐               │
             │      │  PORTIONING   ├───FAULT────►──┤
             │      └────┬──────────┘               │
             │      DONE │                          │
             │      ┌────▼──────────┐               │
             │      │   HEATING     ├───FAULT────►──┤
             │      └────┬──────────┘               │
             │      DONE │                          │
             │      ┌────▼──────────┐               │
             │      │   PLATING     ├───FAULT────►──┤
             │      └────┬──────────┘         ┌─────┴──────┐
             │      DONE │              ──────►│   ERROR    │
             │      ┌────▼──────────┐  │       └─────┬──────┘
             │      │   CLEANING    ├──┘ FAULT       │UNRECOVERABLE
             │      └────┬──────────┘                │(stays in ERROR)
             └──────DONE─┘                           │
                                                     ▼
                                              operator intervention
```

### State responsibilities

| State | Entry action | Exit action | Advance condition |
|---|---|---|---|
| **IDLE** | — | — | Recipe dequeued from `asyncio.Queue` |
| **PORTIONING** | `portioner ON` | `portioner OFF` | Fixed duration (0.5 s) |
| **HEATING** | `heater ON` | `heater OFF` | `temperature ≥ 75 °C` (3 retries, 10 s timeout each) |
| **PLATING** | `plater_arm EXTEND` | `plater_arm RETRACT` | Fixed duration (0.3 s) |
| **CLEANING** | `washer ON` | `washer OFF` | Fixed duration (0.4 s) |
| **ERROR** | — | — | HAL sensor responsive again → RECOVERED; else UNRECOVERABLE |

---

## Project Structure

```
robotic_cell/
├── src/
│   ├── hal.py           IHardwareInterface ABC + MockHAL
│   ├── states.py        State base class + 6 concrete states
│   ├── orchestrator.py  CookingOrchestrator + TRANSITIONS map
│   ├── telemetry.py     TelemetryLogger (aiosqlite, 3 tables)
│   └── api.py           FastAPI REST endpoints
├── tests/
│   ├── test_hal.py       7 tests — MockHAL scenario injection
│   ├── test_states.py    8 tests — FSM transitions + fault injection
│   └── test_telemetry.py 5 tests — aiosqlite writes and queries
├── .github/workflows/
│   └── ci.yml            ruff lint + pytest on ubuntu-latest
└── pyproject.toml        uv project (aiosqlite, fastapi, pytest-asyncio)
```

---

## Quick Start

```bash
uv sync
uv run python -m src.api   # REST API only (no background FSM)
```

To run the full orchestrator with the REST API:

```python
import asyncio
from src.hal import MockHAL
from src.orchestrator import CookingOrchestrator, Recipe
from src.telemetry import TelemetryLogger
from src import api

async def main():
    hal   = MockHAL()
    orch  = CookingOrchestrator(hal)
    telem = TelemetryLogger()
    await telem.open()
    api.init(orch, telem)
    await orch.enqueue(Recipe("burger"))
    await orch.run()

asyncio.run(main())
```

---

## Hardware Abstraction Layer

`IHardwareInterface` defines two async methods:

```python
async def read_sensor(self, sensor_id: str) -> float | None: ...
async def set_output(self, output_id: str, value: Any) -> None: ...
```

`MockHAL` implements both for CI and testing:

```python
hal = MockHAL()

# Inject a scenario — read_sensor returns these values in order
hal.set_scenario("temperature", [20.0, 45.0, 75.0, 80.0])

# Make next set_output("heater") raise OSError
hal.set_output_fail("heater")

# Inspect what was last written to an actuator
hal.get_output("heater")  # → "ON"
```

To run on real hardware, implement `RpiHAL(IHardwareInterface)` that calls `RPi.GPIO.input()` and `RPi.GPIO.output()` — swap it in `main.py` with no other changes.

### Drift-compensated poll loop

```python
async def poll_loop(self, sensor_id, interval=0.1):
    target = time.monotonic()
    while True:
        await self.read_sensor(sensor_id)
        target += interval
        delay = target - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
```

This mirrors PLC cyclic task behaviour: the cycle starts at a fixed wall-clock interval regardless of how long the sensor read takes.

---

## Safety Monitor

`monitor_safety()` runs as an independent asyncio task — it never blocks `run_fsm()`:

```python
async with asyncio.TaskGroup() as tg:
    tg.create_task(self._run_fsm(),        name="fsm")
    tg.create_task(self._monitor_safety(), name="safety")
```

Safety thresholds:

| Sensor | Limit | Action |
|---|---|---|
| `temperature` | > 95 °C | Emit FAULT → ErrorState |
| `pressure` | > 6.0 bar | Emit FAULT → ErrorState |
| `door_locked` | < 0.5 (unlocked) | Emit FAULT → ErrorState (active states only) |

---

## Fault Injection

Three fault scenarios are tested via `MockHAL`:

### SENSOR_NULL
`read_sensor("temperature")` returns `None` during HEATING.

```python
hal.set_scenario("temperature", [None] * 30)
```

The `HeatingState._heat_loop()` checks for `None` before comparing to the target — it surfaces as a timeout, which transitions to `ErrorState` with `error_type="SENSOR_NULL"`.

### HEATING_TIMEOUT
`HeatingState` has a configurable `TIMEOUT_S` (default 10 s). In tests this is reduced to 0.3 s. Three retries with exponential backoff are attempted before transitioning to `ErrorState` with `error_type="HEATING_TIMEOUT"`.

### GPIO_WRITE_FAIL
`set_output("heater")` raises `OSError`. State `enter()` and `exit()` use `safe_output()`:

```python
@staticmethod
async def safe_output(ctx, output_id, value):
    try:
        await ctx.hal.set_output(output_id, value)
    except OSError:
        pass   # isolated — FSM continues
```

The FSM advances despite the hardware failure. The operator is expected to detect this via telemetry or an external hardware monitor.

---

## Telemetry

Three SQLite tables (written via `aiosqlite`):

```sql
CREATE TABLE state_transitions (
    ts             REAL PRIMARY KEY,
    from_state     TEXT NOT NULL,
    to_state       TEXT NOT NULL,
    trigger_event  TEXT NOT NULL,
    duration_ms    REAL
);

CREATE TABLE sensor_readings (
    ts        REAL,
    sensor_id TEXT NOT NULL,
    value     REAL,
    unit      TEXT
);

CREATE TABLE fault_events (
    ts                REAL PRIMARY KEY,
    origin_state      TEXT NOT NULL,
    sensor_id         TEXT NOT NULL,
    error_type        TEXT NOT NULL,
    recovery_attempts INTEGER DEFAULT 0,
    resolved          INTEGER DEFAULT 0
);
```

Query via REST API:

```bash
curl "http://localhost:8000/api/logs/transitions?limit=10"
curl "http://localhost:8000/api/logs/faults"
```

---

## Testing

```bash
uv run pytest tests/ -v
```

**20/20 tests across 3 suites:**

| Suite | n | What's covered |
|---|---|---|
| `test_hal.py` | 7 | Default sensor value, scenario succession, `None` injection, output tracking, OSError injection, one-shot fail (resets after), scenario exhaustion fallback |
| `test_states.py` | 8 | Starts in IDLE, IDLE→PORTIONING on recipe, full happy path (all states visited), SENSOR_NULL fault, HEATING_TIMEOUT, error recovery to IDLE, safety monitor overtemp, GPIO write fail isolation |
| `test_telemetry.py` | 5 | Schema creation, log + retrieve transition, sensor log, fault event, DESC ordering |

---

## API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/status` | Current FSM state, fault info, queue depth |
| `POST` | `/api/enqueue` | Push a recipe onto the FIFO queue |
| `GET` | `/api/logs/transitions` | Recent state transitions (default limit 20) |
| `GET` | `/api/logs/faults` | Recent fault events (default limit 10) |
| `GET` | `/health` | Liveness probe |

**Status response:**
```json
{
  "state": "HEATING",
  "fault": null,
  "queue_depth": 0
}
```

**Fault status response:**
```json
{
  "state": "ERROR",
  "fault": {
    "origin_state": "HEATING",
    "sensor_id": "temperature",
    "error_type": "HEATING_TIMEOUT"
  },
  "queue_depth": 1
}
```

---

## Incident Report — HEATING_TIMEOUT in Production

*This mock incident report mirrors Level-3 support runbook format used in production OT environments.*

### Observed symptom
Cell entered ERROR state mid-cycle at 03:14 UTC. Operator log: "cell stopped heating, alarm light on, no output for 8 minutes."

### Hypothesis
Network latency between the sensor polling coroutine and the temperature probe caused read calls to block beyond the 10 s timeout window.

### Evidence from telemetry

```sql
SELECT ts, sensor_id, value FROM sensor_readings
WHERE sensor_id = 'temperature'
  AND ts BETWEEN 1716000000 AND 1716000060
ORDER BY ts;
```

Results showed a **4.2 s gap** in temperature readings starting at 03:14:07 UTC — confirmed by `sensor_readings` table. The `fault_events` table recorded `error_type=HEATING_TIMEOUT`, `origin_state=HEATING`, `recovery_attempts=3`.

### Root cause
`HeatingState._heat_loop()` used a fixed 10 s `asyncio.wait_for` timeout with no retry. Under network jitter, all three retries expired before the sensor recovered.

### Fix applied

1. **Increased `TIMEOUT_S`** from 10 s to 30 s (one standard deviation above observed p99 latency of 8.4 s)
2. **Added exponential backoff** between retries (`0.2 s × 2^attempt`)
3. **Added sensor read logging** before each comparison so the gap is visible in telemetry even if the read succeeds

### Verification
- `test_heating_timeout_causes_error_state` updated to use `TIMEOUT_S = 0.3 s` — still passes
- New regression test: `test_heating_recovers_within_30s` — verifies cell completes heating when sensor recovers after 8 s delay
