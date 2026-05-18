"""FastAPI REST API — IT-side interface to the OT orchestrator."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from .orchestrator import CookingOrchestrator, Recipe
from .telemetry import TelemetryLogger

app = FastAPI(title="Robotic Cell Orchestration Engine", version="1.0.0")

_orchestrator: CookingOrchestrator | None = None
_telemetry:    TelemetryLogger | None = None


def init(orchestrator: CookingOrchestrator, telemetry: TelemetryLogger) -> None:
    global _orchestrator, _telemetry
    _orchestrator = orchestrator
    _telemetry    = telemetry


class RecipeRequest(BaseModel):
    name:      str
    timeout_s: float = 60.0


@app.get("/api/status")
async def status() -> dict:
    if not _orchestrator:
        raise HTTPException(503, "Orchestrator not initialised")
    return {
        "state": _orchestrator.state_name,
        "fault": (
            {
                "origin_state": _orchestrator.fault.origin_state,
                "sensor_id":    _orchestrator.fault.sensor_id,
                "error_type":   _orchestrator.fault.error_type,
            }
            if _orchestrator.fault else None
        ),
        "queue_depth": _orchestrator.recipe_queue.qsize(),
    }


@app.post("/api/enqueue", status_code=202)
async def enqueue(req: RecipeRequest) -> dict:
    if not _orchestrator:
        raise HTTPException(503, "Orchestrator not initialised")
    await _orchestrator.enqueue(Recipe(name=req.name, timeout_s=req.timeout_s))
    return {"queued": req.name}


@app.get("/api/logs/transitions")
async def transitions(limit: int = 20) -> list:
    if not _telemetry:
        raise HTTPException(503, "Telemetry not initialised")
    return await _telemetry.recent_transitions(limit)


@app.get("/api/logs/faults")
async def faults(limit: int = 10) -> list:
    if not _telemetry:
        raise HTTPException(503, "Telemetry not initialised")
    return await _telemetry.recent_faults(limit)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
