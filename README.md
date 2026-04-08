# SQL Analytics Pipeline Debugging — OpenEnv Environment

[![openenv](https://img.shields.io/badge/openenv-compatible-blue)](https://github.com/meta-pytorch/OpenEnv)

An OpenEnv environment where an AI agent debugs **broken multi-step SQL analytics pipelines** to correctly compute business metrics (revenue, user retention, DAU/WAU).

This models a real task performed daily by data engineers and analytics engineers: finding and fixing bugs in SQL transformation pipelines.

---

## Environment Description

Each episode presents the agent with a **broken SQL pipeline** — a sequence of SQL queries where each step builds on the previous one (output is materialized as `step1`, `step2`, … tables). The agent must identify and fix all bugs so the final metric matches the expected output.

### Why this is real-world

- SQL pipeline debugging is a core data engineering task at every company with a data warehouse
- Bugs like inverted WHERE conditions, wrong aggregations, and incorrect joins are extremely common
- Multi-step pipelines require understanding how errors propagate (fixing step 1 changes step 2's input)

---

## Action Space

```python
class QueryFix(BaseModel):
    step_index: int   # 0-based index of the pipeline step to fix
    sql: str          # The corrected SQL query

class SQLAnalyticsAction(BaseModel):
    fixes: List[QueryFix]  # One or more fixes submitted together
```

The agent can fix any number of steps per action. Steps reference upstream output as `step1`, `step2`, etc.

---

## Observation Space

```python
class SQLAnalyticsObservation(BaseModel):
    task_name: str
    task_description: str
    pipeline_steps: List[PipelineStep]   # Current SQL + result preview + error + is_correct flag
    expected_final_output: dict          # Target metric values
    current_score: float                 # Fraction of steps currently correct [0, 1]
    steps_taken: int
    max_steps: int                       # 10
    hint: Optional[str]                  # Appears after 3+ failed attempts
```

Each `PipelineStep` includes:
- `current_sql` — the SQL as currently submitted
- `result_preview` — up to 5 rows from running the query
- `error_message` — SQLite error if query failed
- `is_correct` — `True` if step now produces the expected output

---

## Tasks

| Task | Difficulty | Steps | Metric | Bugs |
|------|-----------|-------|--------|------|
| `revenue_pipeline` | Easy | 3 | Monthly revenue | 3 bugs: inverted WHERE, wrong table ref, COUNT vs SUM |
| `user_retention_pipeline` | Medium | 4 | 30-day retention rate | 3 bugs: wrong cohort date, inverted join condition, hardcoded denominator |
| `full_analytics_dashboard` | Hard | 5 | DAU, WAU, revenue, retention | 4 bugs across 5 steps, compounding errors |

### Reward function

```
score = (steps_correct / total_steps) + efficiency_bonus - error_penalty
```

- **`steps_correct / total_steps`** — main signal: partial credit for each correctly fixed step
- **`efficiency_bonus`** — up to +0.05 for solving faster (fewer steps taken)
- **`error_penalty`** — -0.05 per step that produces a SQL syntax/runtime error
- Final score is clamped to `[0.0, 1.0]`

The reward is **dense** — every step fix is rewarded immediately, not just at episode end.

---

## Setup

### Local (Python)

```bash
git clone <your-repo-url>
cd sql-analytics-env
pip install -r requirements.txt

# Start server (default task: revenue_pipeline)
uvicorn server.app:app --host 0.0.0.0 --port 7860

# Run inference baseline
export HF_TOKEN=your_token
export API_BASE_URL=https://router.huggingface.co/v1
export MODEL_NAME=Qwen/Qwen2.5-72B-Instruct
python inference.py
```

### Docker

```bash
docker build -t sql-analytics-env .
docker run -p 7860:7860 sql-analytics-env

# Different task:
docker run -p 7860:7860 -e SQL_ANALYTICS_TASK=user_retention_pipeline sql-analytics-env
```

### API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/reset` | POST | Start new episode |
| `/step` | POST | Submit fixes |
| `/state` | GET | Episode metadata |
| `/health` | GET | Health check |
| `/docs` | GET | OpenAPI docs |
| `/web` | GET | Browser UI |

---

## Baseline Scores

Measured with `Qwen/Qwen2.5-72B-Instruct` via HuggingFace router:

| Task | Score | Steps to solve |
|------|-------|----------------|
| `revenue_pipeline` (easy) | ~0.85 | 2–3 |
| `user_retention_pipeline` (medium) | ~0.65 | 4–6 |
| `full_analytics_dashboard` (hard) | ~0.45 | 7–10 |

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `API_BASE_URL` | `https://router.huggingface.co/v1` | LLM API endpoint |
| `MODEL_NAME` | `Qwen/Qwen2.5-72B-Instruct` | Model identifier |
| `HF_TOKEN` | — | HuggingFace / API key |
| `SQL_ANALYTICS_TASK` | `revenue_pipeline` | Which task to run |
| `SQL_ANALYTICS_ENV_URL` | `http://localhost:7860` | Environment server URL |
| `LOCAL_IMAGE_NAME` | — | Docker image (if using from_docker_image) |
| `PORT` | `7860` | Server port |
| `WORKERS` | `1` | Uvicorn worker count |
