"""Async SQLite telemetry logger — three tables, batch writes via aiosqlite."""
from __future__ import annotations

import time
from pathlib import Path

import aiosqlite

DB_PATH = Path("data/telemetry.db")


class TelemetryLogger:
    """Logs state transitions, sensor readings, and fault events asynchronously."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self._path = db_path
        self._db: aiosqlite.Connection | None = None

    async def open(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(self._path)
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._init_schema()

    async def close(self) -> None:
        if self._db:
            await self._db.close()
            self._db = None

    async def _init_schema(self) -> None:
        assert self._db
        await self._db.executescript("""
            CREATE TABLE IF NOT EXISTS state_transitions (
                ts             REAL PRIMARY KEY,
                from_state     TEXT NOT NULL,
                to_state       TEXT NOT NULL,
                trigger_event  TEXT NOT NULL,
                duration_ms    REAL
            );
            CREATE TABLE IF NOT EXISTS sensor_readings (
                ts        REAL,
                sensor_id TEXT NOT NULL,
                value     REAL,
                unit      TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_sensor_ts ON sensor_readings(sensor_id, ts DESC);
            CREATE TABLE IF NOT EXISTS fault_events (
                ts                 REAL PRIMARY KEY,
                origin_state       TEXT NOT NULL,
                sensor_id          TEXT NOT NULL,
                error_type         TEXT NOT NULL,
                recovery_attempts  INTEGER DEFAULT 0,
                resolved           INTEGER DEFAULT 0
            );
        """)
        await self._db.commit()

    async def log_transition(
        self, from_state: str, to_state: str, event: str, duration_ms: float = 0.0
    ) -> None:
        assert self._db
        await self._db.execute(
            "INSERT OR REPLACE INTO state_transitions VALUES (?,?,?,?,?)",
            (time.time(), from_state, to_state, event, duration_ms),
        )
        await self._db.commit()

    async def log_sensor(self, sensor_id: str, value: float | None, unit: str = "") -> None:
        assert self._db
        await self._db.execute(
            "INSERT INTO sensor_readings VALUES (?,?,?,?)",
            (time.time(), sensor_id, value, unit),
        )
        await self._db.commit()

    async def log_fault(
        self, origin_state: str, sensor_id: str, error_type: str,
        recovery_attempts: int = 0, resolved: bool = False,
    ) -> None:
        assert self._db
        await self._db.execute(
            "INSERT OR REPLACE INTO fault_events VALUES (?,?,?,?,?,?)",
            (time.time(), origin_state, sensor_id, error_type,
             recovery_attempts, int(resolved)),
        )
        await self._db.commit()

    async def recent_transitions(self, limit: int = 20) -> list[dict]:
        assert self._db
        async with self._db.execute(
            "SELECT * FROM state_transitions ORDER BY ts DESC LIMIT ?", (limit,)
        ) as cur:
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) async for row in cur]

    async def recent_faults(self, limit: int = 10) -> list[dict]:
        assert self._db
        async with self._db.execute(
            "SELECT * FROM fault_events ORDER BY ts DESC LIMIT ?", (limit,)
        ) as cur:
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) async for row in cur]
