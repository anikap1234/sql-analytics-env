"""
HTTP client for the SQL Analytics Pipeline Debugging environment.

Usage (sync):
    from client import SQLAnalyticsEnvClient, SQLAnalyticsAction, QueryFix

    with SQLAnalyticsEnvClient(base_url="http://localhost:7860").sync() as env:
        result = env.reset()
        obs = result.observation
        result = env.step(SQLAnalyticsAction(fixes=[QueryFix(step_index=0, sql="SELECT ...")]))

Usage (async):
    async with SQLAnalyticsEnvClient(base_url="http://localhost:7860") as env:
        result = await env.reset()
        result = await env.step(SQLAnalyticsAction(...))
"""

import asyncio
from typing import Any, Dict, Optional

import httpx

from models import (
    SQLAnalyticsAction,
    SQLAnalyticsObservation,
    SQLAnalyticsState,
    QueryFix,
)


class StepResult:
    def __init__(self, observation: SQLAnalyticsObservation, reward: float, done: bool, info: Dict):
        self.observation = observation
        self.reward = reward
        self.done = done
        self.info = info


class _SyncWrapper:
    """Synchronous wrapper around the async client."""
    def __init__(self, client: "SQLAnalyticsEnvClient"):
        self._client = client
        self._loop = asyncio.new_event_loop()

    def __enter__(self):
        self._loop.run_until_complete(self._client.__aenter__())
        return self

    def __exit__(self, *args):
        self._loop.run_until_complete(self._client.__aexit__(*args))
        self._loop.close()

    def reset(self) -> StepResult:
        return self._loop.run_until_complete(self._client.reset())

    def step(self, action: SQLAnalyticsAction) -> StepResult:
        return self._loop.run_until_complete(self._client.step(action))

    def state(self) -> SQLAnalyticsState:
        return self._loop.run_until_complete(self._client.state())

    def close(self):
        self._loop.run_until_complete(self._client.close())


class SQLAnalyticsEnvClient:
    """Async HTTP client for the SQL Analytics environment."""

    def __init__(self, base_url: str = "http://localhost:7860"):
        self.base_url = base_url.rstrip("/")
        self._http: Optional[httpx.AsyncClient] = None

    async def __aenter__(self):
        self._http = httpx.AsyncClient(base_url=self.base_url, timeout=30.0)
        return self

    async def __aexit__(self, *args):
        await self.close()

    def sync(self) -> _SyncWrapper:
        return _SyncWrapper(self)

    async def reset(self) -> StepResult:
        resp = await self._http.post("/reset", json={})
        resp.raise_for_status()
        data = resp.json()
        obs = SQLAnalyticsObservation(**data["observation"])
        return StepResult(observation=obs, reward=data.get("reward", 0.0), done=data.get("done", False), info={})

    async def step(self, action: SQLAnalyticsAction) -> StepResult:
        resp = await self._http.post("/step", json={"action": action.model_dump()})
        resp.raise_for_status()
        data = resp.json()
        obs = SQLAnalyticsObservation(**data["observation"])
        return StepResult(observation=obs, reward=data["reward"], done=data["done"], info=data.get("info", {}))

    async def state(self) -> SQLAnalyticsState:
        resp = await self._http.get("/state")
        resp.raise_for_status()
        return SQLAnalyticsState(**resp.json()["state"])

    async def close(self):
        if self._http:
            await self._http.aclose()
            self._http = None

    @classmethod
    async def from_docker_image(cls, image_name: str, port: int = 7860) -> "SQLAnalyticsEnvClient":
        """Start a Docker container and connect to it."""
        import subprocess, time
        container_id = subprocess.check_output([
            "docker", "run", "-d", "-p", f"{port}:7860", image_name
        ]).decode().strip()
        time.sleep(3)  # wait for startup
        client = cls(base_url=f"http://localhost:{port}")
        client._container_id = container_id
        return client
