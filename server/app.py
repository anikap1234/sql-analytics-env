"""
FastAPI server for the SQL Analytics Pipeline Debugging OpenEnv environment.

Endpoints (OpenEnv spec):
  POST /reset   — start new episode, return initial observation
  POST /step    — apply action, return observation + reward + done
  GET  /state   — return current episode state
  GET  /health  — health check
  GET  /docs    — OpenAPI documentation (automatic)
  GET  /web     — simple web UI for manual testing
"""

import os
import json
import asyncio
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import sys

# Works whether uvicorn is run from project root OR from server/ directory
_HERE = os.path.dirname(os.path.abspath(__file__))   # .../server/
_ROOT = os.path.dirname(_HERE)                        # .../sql-analytics-env/
for _p in (_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from models import SQLAnalyticsAction, SQLAnalyticsObservation, SQLAnalyticsState
from environment import SQLAnalyticsEnvironment      # server/environment.py

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

TASK_NAME = os.getenv("SQL_ANALYTICS_TASK", "revenue_pipeline")

_env: Optional[SQLAnalyticsEnvironment] = None
_lock = asyncio.Lock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _env
    _env = SQLAnalyticsEnvironment(task_name=TASK_NAME)
    yield
    if _env:
        _env.close()


app = FastAPI(
    title="SQL Analytics Pipeline Debugging",
    description=(
        "OpenEnv environment where an AI agent debugs broken SQL analytics pipelines "
        "to correctly compute business metrics (revenue, retention, DAU/WAU)."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Request / Response schemas (thin wrappers around Pydantic models)
# ---------------------------------------------------------------------------

class ResetResponse(BaseModel):
    observation: SQLAnalyticsObservation
    done: bool = False
    reward: float = 0.0


class StepRequest(BaseModel):
    action: SQLAnalyticsAction


class StepResponse(BaseModel):
    observation: SQLAnalyticsObservation
    reward: float
    done: bool
    info: Dict[str, Any] = {}


class StateResponse(BaseModel):
    state: SQLAnalyticsState


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    return {"status": "healthy", "task": TASK_NAME}


class ResetRequest(BaseModel):
    task_name: Optional[str] = None

@app.post("/reset", response_model=ResetResponse)
async def reset(body: ResetRequest = ResetRequest()):
    """Reset the environment and return the initial (broken) pipeline observation."""
    global _env, TASK_NAME
    async with _lock:
        task = body.task_name or TASK_NAME
        _env = SQLAnalyticsEnvironment(task_name=task)
        obs = _env.reset()
    return ResetResponse(observation=obs)


@app.post("/step", response_model=StepResponse)
async def step(body: StepRequest):
    """Submit query fixes and receive updated observation + reward."""
    if _env is None:
        raise HTTPException(status_code=400, detail="Environment not initialised. Call /reset first.")
    async with _lock:
        try:
            obs, reward, done, info = _env.step(body.action)
        except RuntimeError as e:
            raise HTTPException(status_code=400, detail=str(e))
    return StepResponse(observation=obs, reward=reward, done=done, info=info)


@app.get("/state", response_model=StateResponse)
async def state():
    """Return current episode metadata."""
    if _env is None:
        raise HTTPException(status_code=400, detail="Environment not initialised. Call /reset first.")
    s = _env.state()
    return StateResponse(state=s)


# ---------------------------------------------------------------------------
# Web UI for manual testing
# ---------------------------------------------------------------------------

@app.get("/web", response_class=HTMLResponse)
async def web_ui():
    return HTMLResponse(content="""
<!DOCTYPE html>
<html>
<head>
  <title>SQL Analytics Env</title>
  <style>
    body { font-family: monospace; max-width: 960px; margin: 40px auto; padding: 0 20px; background: #0d1117; color: #c9d1d9; }
    h1 { color: #58a6ff; }
    button { background: #238636; color: white; border: none; padding: 8px 16px; cursor: pointer; border-radius: 4px; margin: 4px; }
    button:hover { background: #2ea043; }
    pre { background: #161b22; padding: 12px; border-radius: 6px; overflow-x: auto; font-size: 12px; }
    textarea { width: 100%; height: 120px; background: #161b22; color: #c9d1d9; border: 1px solid #30363d; padding: 8px; font-family: monospace; border-radius: 4px; }
    .label { color: #8b949e; font-size: 12px; margin-top: 12px; }
  </style>
</head>
<body>
  <h1>SQL Analytics Pipeline Debugger</h1>
  <button onclick="doReset()">Reset Episode</button>
  <button onclick="doState()">Get State</button>
  <div class="label">Action JSON (fixes array):</div>
  <textarea id="actionInput">{"fixes": [{"step_index": 0, "sql": "SELECT * FROM orders WHERE status = 'completed';"}]}</textarea>
  <br>
  <button onclick="doStep()">Submit Fix</button>
  <div class="label">Response:</div>
  <pre id="output">Click Reset to start...</pre>
  <script>
    async function doReset() {
      const r = await fetch('/reset', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
      document.getElementById('output').textContent = JSON.stringify(await r.json(), null, 2);
    }
    async function doState() {
      const r = await fetch('/state');
      document.getElementById('output').textContent = JSON.stringify(await r.json(), null, 2);
    }
    async function doStep() {
      const action = JSON.parse(document.getElementById('actionInput').value);
      const r = await fetch('/step', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({action})});
      document.getElementById('output').textContent = JSON.stringify(await r.json(), null, 2);
    }
  </script>
</body>
</html>
""")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "server.app:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", 7860)),
        workers=int(os.getenv("WORKERS", 1)),
    )