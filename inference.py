"""
inference.py — SQL Analytics Pipeline Debugging Baseline Inference Script

MANDATORY FORMAT (stdout):
  [START] task=<task_name> env=<benchmark> model=<model_name>
  [STEP]  step=<n> action=<action_str> reward=<0.00> done=<true|false> error=<msg|null>
  [END]   success=<true|false> steps=<n> score=<score> rewards=<r1,r2,...,rn>

Environment variables:
  API_BASE_URL        LLM endpoint (default: HuggingFace router)
  MODEL_NAME          Model identifier
  HF_TOKEN            HuggingFace / API key
  SQL_ANALYTICS_TASK  Which task to run (default: revenue_pipeline)
  SQL_ANALYTICS_ENV_URL  Base URL of running environment (default: http://localhost:7860)
  LOCAL_IMAGE_NAME    Docker image name (if using from_docker_image)
"""

import asyncio
import json
import os
import sys
import textwrap
from typing import List, Optional

from openai import OpenAI

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

API_KEY = os.getenv("HF_TOKEN") or os.getenv("API_KEY") or "dummy"
API_BASE_URL = os.getenv("API_BASE_URL") or "https://router.huggingface.co/v1"
MODEL_NAME = os.getenv("MODEL_NAME") or "Qwen/Qwen2.5-72B-Instruct"
TASK_NAME = os.getenv("SQL_ANALYTICS_TASK") or "revenue_pipeline"
ENV_URL = os.getenv("SQL_ANALYTICS_ENV_URL") or "http://localhost:7860"
IMAGE_NAME = os.getenv("LOCAL_IMAGE_NAME")
BENCHMARK = "sql_analytics_env"

MAX_STEPS = 10
TEMPERATURE = 0.2
MAX_TOKENS = 1024
SUCCESS_SCORE_THRESHOLD = 0.8

# ---------------------------------------------------------------------------
# Logging helpers (strict format)
# ---------------------------------------------------------------------------

def log_start(task: str, env: str, model: str) -> None:
    print(f"[START] task={task} env={env} model={model}", flush=True)

def log_step(step: int, action: str, reward: float, done: bool, error: Optional[str]) -> None:
    error_val = error if error else "null"
    done_val = str(done).lower()
    # Collapse action to single line, truncate for readability
    action_oneline = action.replace("\n", " ").replace("\r", "")[:500]
    print(
        f"[STEP] step={step} action={action_oneline} reward={reward:.2f} done={done_val} error={error_val}",
        flush=True,
    )

def log_end(success: bool, steps: int, score: float, rewards: List[float]) -> None:
    rewards_str = ",".join(f"{r:.2f}" for r in rewards)
    print(f"[END] success={str(success).lower()} steps={steps} score={score:.3f} rewards={rewards_str}", flush=True)

# ---------------------------------------------------------------------------
# LLM helpers
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = textwrap.dedent("""
You are an expert SQL data engineer debugging a broken multi-step SQL analytics pipeline.

CRITICAL TABLE NAMING RULE:
- Step at index 0 saves its output as a temp table called: step1
- Step at index 1 saves its output as a temp table called: step2
- Step at index 2 saves its output as a temp table called: step3
- Pattern: table_name = "step" + (step_index + 1)
- NEVER use step0, step_0, or the step_name as a table name.
- Example: if step_index=0 produces filtered orders, then step_index=1 must SELECT FROM step1

TASK: Fix the bugs in the pipeline steps so the final step produces the expected output.

OUTPUT FORMAT — return ONLY a JSON object, no markdown fences, no explanation:
{
  "fixes": [
    {"step_index": <int>, "sql": "<corrected SQL>"},
    ...
  ]
}

Rules:
- Fix every step that has a bug. You may fix multiple steps in one response.
- The SQL must be valid SQLite syntax.
- Do not change correct steps (marked CORRECT).
- Return ONLY the JSON object. No text before or after it.
""").strip()

def build_user_prompt(obs_dict: dict, step: int) -> str:
    pipeline = obs_dict["pipeline_steps"]
    expected = obs_dict["expected_final_output"]
    n = len(pipeline)
    lines = [
        f"Task: {obs_dict['task_name']}",
        f"Description: {obs_dict['task_description']}",
        "",
        f"Expected final output of the LAST step:",
        json.dumps(expected['rows'], indent=2),
        "",
        "TABLE NAME REFERENCE (memorize this):",
    ]
    for ps in pipeline:
        table_out = f"step{ps['step_index'] + 1}"
        table_in  = f"step{ps['step_index']}" if ps['step_index'] > 0 else "(base tables)"
        lines.append(f"  step_index={ps['step_index']} reads from {table_in}, saves output as {table_out}")
    lines.append("")
    lines.append("Pipeline steps to fix:")
    for ps in pipeline:
        status = "CORRECT" if ps["is_correct"] else "WRONG — NEEDS FIX"
        table_in  = f"step{ps['step_index']}" if ps['step_index'] > 0 else "base tables"
        table_out = f"step{ps['step_index'] + 1}"
        lines.append(f"\n[step_index={ps['step_index']}] {ps['step_name']} | reads:{table_in} → saves_as:{table_out} | {status}")
        lines.append(f"Description: {ps['description']}")
        lines.append(f"Current SQL:")
        lines.append(ps['current_sql'])
        if ps.get("error_message"):
            lines.append(f"ERROR: {ps['error_message']}")
        elif ps.get("result_preview"):
            preview = ps['result_preview'][:2]
            lines.append(f"Current result (first 2 rows): {json.dumps(preview)}")
    if obs_dict.get("hint"):
        lines.append(f"\nHINT: {obs_dict['hint']}")
    lines.append(f"\nAttempt {step}/{obs_dict['max_steps']}. Return ONLY the JSON object with fixes.")
    return "\n".join(lines)

def get_model_action(client: OpenAI, obs_dict: dict, step: int) -> dict:
    """Call the LLM and parse its JSON fix response."""
    user_prompt = build_user_prompt(obs_dict, step)
    try:
        completion = client.chat.completions.create(
            model=MODEL_NAME,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=TEMPERATURE,
            max_tokens=MAX_TOKENS,
            stream=False,
        )
        text = (completion.choices[0].message.content or "").strip()
        # Strip markdown fences if present
        if text.startswith("```"):
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        parsed = json.loads(text)
        return parsed
    except Exception as exc:
        print(f"[DEBUG] LLM parse error: {exc}", flush=True)
        # Fallback: return empty fixes
        return {"fixes": []}

# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

ALL_TASKS = ["revenue_pipeline", "user_retention_pipeline", "full_analytics_dashboard"]

async def run_task(task_name: str, client: OpenAI, base_url: str) -> None:
    """Run one full episode for a given task."""
    import httpx

    http = httpx.AsyncClient(base_url=base_url, timeout=30.0)

    rewards: List[float] = []
    steps_taken = 0
    score = 0.0
    success = False
    last_error = None

    log_start(task=task_name, env=BENCHMARK, model=MODEL_NAME)

    try:
        # Set the task via query param (server uses env var; for multi-task we restart or use task param)
        resp = await http.post("/reset", json={"task_name": task_name})
        resp.raise_for_status()
        data = resp.json()
        obs = data["observation"]
        reward = data.get("reward", 0.0)
        done = data.get("done", False)

        for step in range(1, MAX_STEPS + 1):
            if done:
                break

            action_dict = get_model_action(client, obs, step)
            action_str = json.dumps(action_dict).replace("\n", " ")
            last_error = None

            try:
                resp = await http.post("/step", json={"action": action_dict})
                resp.raise_for_status()
                step_data = resp.json()
                obs = step_data["observation"]
                reward = step_data["reward"]
                done = step_data["done"]
                info = step_data.get("info", {})
            except Exception as exc:
                reward = 0.0
                done = False
                last_error = str(exc)
                info = {}

            rewards.append(reward)
            steps_taken = step
            score = reward  # reward IS the current score (fraction of steps correct)

            log_step(step=step, action=action_str, reward=reward, done=done, error=last_error)

            if done:
                break

        success = score >= SUCCESS_SCORE_THRESHOLD

    except Exception as exc:
        last_error = str(exc)
        print(f"[DEBUG] Episode error: {exc}", flush=True)
    finally:
        try:
            await http.aclose()
        except Exception:
            pass
        log_end(success=success, steps=steps_taken, score=score, rewards=rewards)


async def main() -> None:
    client = OpenAI(base_url=API_BASE_URL, api_key=API_KEY)

    # Determine which tasks to run
    single_task = os.getenv("SQL_ANALYTICS_TASK")
    tasks_to_run = [single_task] if single_task else ALL_TASKS

    for task_name in tasks_to_run:
        # Each task requires the server to be running with that task loaded.
        # In the HF Space, SQL_ANALYTICS_TASK env var controls which task is active.
        # For multi-task baseline we run against the default server sequentially.
        await run_task(task_name, client, ENV_URL)


if __name__ == "__main__":
    asyncio.run(main())