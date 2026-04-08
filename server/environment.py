"""
SQL Analytics Pipeline Debugging — Core Environment Logic

Three tasks of increasing difficulty:
  1. revenue_pipeline    (easy)   — 3-step, monthly revenue
  2. user_retention_pipeline (medium) — 4-step, 30-day retention
  3. full_analytics_dashboard (hard) — 5-step, multi-metric with compounding bugs
"""

import os
import sys
import sqlite3
import textwrap
from copy import deepcopy
from typing import Any, Dict, List, Optional, Tuple

# Ensure project root is on path so 'models' is importable
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from models import (
    PipelineStep,
    QueryFix,
    SQLAnalyticsAction,
    SQLAnalyticsObservation,
    SQLAnalyticsReward,
    SQLAnalyticsState,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run_sql(conn: sqlite3.Connection, sql: str) -> Tuple[Optional[List[Dict]], Optional[str]]:
    """Execute SQL and return (rows, error). Rows are list of dicts."""
    try:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = [dict(zip(cols, row)) for row in cur.fetchall()]
        return rows, None
    except Exception as exc:
        return None, str(exc)


def _rows_match(actual: Optional[List[Dict]], expected: List[Dict], tolerance: float = 0.01) -> bool:
    """Compare result rows, allowing numeric tolerance.
    
    Handles the case where values may have been cast to strings through temp-table
    materialisation — always attempts numeric comparison first.
    """
    if actual is None:
        return False
    if len(actual) != len(expected):
        return False
    for a, e in zip(actual, expected):
        if set(a.keys()) != set(e.keys()):
            return False
        for k in e:
            av, ev = a.get(k), e[k]
            # Always try numeric comparison first (handles TEXT→float coercion)
            try:
                fav, fev = float(str(av)), float(str(ev))
                if abs(fav - fev) > tolerance * max(abs(fev), 1):
                    return False
            except (TypeError, ValueError):
                # Fall back to string comparison
                if str(av) != str(ev):
                    return False
    return True


# ---------------------------------------------------------------------------
# Task 1: Revenue Pipeline (Easy)
# ---------------------------------------------------------------------------

REVENUE_SCHEMA = textwrap.dedent("""
    CREATE TABLE IF NOT EXISTS orders (
        order_id   INTEGER PRIMARY KEY,
        user_id    INTEGER,
        amount     REAL,
        status     TEXT,          -- 'completed' | 'refunded' | 'pending'
        order_date TEXT           -- YYYY-MM-DD
    );
""")

REVENUE_DATA = [
    (1,  10, 120.0,  'completed', '2024-01-05'),
    (2,  11, 200.0,  'completed', '2024-01-12'),
    (3,  12,  50.0,  'refunded',  '2024-01-18'),
    (4,  10,  80.0,  'completed', '2024-01-22'),
    (5,  13, 300.0,  'completed', '2024-02-03'),
    (6,  14, 150.0,  'completed', '2024-02-14'),
    (7,  15,  60.0,  'refunded',  '2024-02-20'),
    (8,  11,  90.0,  'completed', '2024-02-25'),
    (9,  16, 400.0,  'completed', '2024-03-07'),
    (10, 17, 250.0,  'pending',   '2024-03-15'),
]

# Broken pipeline — agents must fix these
REVENUE_BROKEN_PIPELINE = [
    {
        "step_name": "filter_valid_orders",
        "description": "Keep only completed orders (exclude refunded and pending)",
        # BUG: uses != instead of =, so it keeps refunded/pending and drops completed
        "sql": "SELECT * FROM orders WHERE status != 'completed';",
    },
    {
        "step_name": "extract_month",
        "description": "Add a month column (YYYY-MM) from order_date",
        # BUG: reads from 'orders' instead of the previous step's temp table
        "sql": "SELECT *, strftime('%Y-%m', order_date) AS month FROM orders;",
    },
    {
        "step_name": "compute_monthly_revenue",
        "description": "Sum amount grouped by month",
        # BUG: uses COUNT(amount) instead of SUM(amount)
        "sql": "SELECT month, COUNT(amount) AS monthly_revenue FROM step2 GROUP BY month;",
    },
]

# Correct pipeline
REVENUE_CORRECT_PIPELINE = [
    "SELECT * FROM orders WHERE status = 'completed';",
    "SELECT *, strftime('%Y-%m', order_date) AS month FROM step1;",
    "SELECT month, SUM(amount) AS monthly_revenue FROM step2 GROUP BY month;",
]

REVENUE_EXPECTED_FINAL = [
    {"month": "2024-01", "monthly_revenue": 400.0},
    {"month": "2024-02", "monthly_revenue": 540.0},
    {"month": "2024-03", "monthly_revenue": 400.0},
]


# ---------------------------------------------------------------------------
# Task 2: User Retention Pipeline (Medium)
# ---------------------------------------------------------------------------

RETENTION_SCHEMA = textwrap.dedent("""
    CREATE TABLE IF NOT EXISTS signups (
        user_id    INTEGER PRIMARY KEY,
        signup_date TEXT   -- YYYY-MM-DD
    );
    CREATE TABLE IF NOT EXISTS activity (
        user_id       INTEGER,
        activity_date TEXT   -- YYYY-MM-DD
    );
""")

RETENTION_SIGNUPS = [
    (1, '2024-01-01'), (2, '2024-01-01'), (3, '2024-01-01'),
    (4, '2024-01-01'), (5, '2024-01-01'),
    (6, '2024-01-02'), (7, '2024-01-02'), (8, '2024-01-02'),
]

RETENTION_ACTIVITY = [
    # Users 1,2,3 active within 30 days of signup
    (1, '2024-01-15'), (1, '2024-01-25'),
    (2, '2024-01-20'),
    (3, '2024-01-30'),
    # User 4 active but only after 31 days — should NOT count
    (4, '2024-02-05'),
    # User 5 never active
    # Users 6,7 retained from day 2 cohort
    (6, '2024-01-20'), (6, '2024-02-01'),
    (7, '2024-01-25'),
    # User 8 active after 31 days from signup — not retained
    (8, '2024-02-10'),
]

RETENTION_BROKEN_PIPELINE = [
    {
        "step_name": "cohort_jan1",
        "description": "Get all users who signed up on 2024-01-01",
        # BUG: wrong date — uses 2024-01-02 instead of 2024-01-01
        "sql": "SELECT user_id, signup_date FROM signups WHERE signup_date = '2024-01-02';",
    },
    {
        "step_name": "active_within_30d",
        "description": "Find users who had any activity within 30 days of their signup date",
        # BUG: uses > 30 (more than 30) instead of <= 30
        "sql": textwrap.dedent("""
            SELECT DISTINCT a.user_id
            FROM activity a
            JOIN step1 s ON a.user_id = s.user_id
            WHERE julianday(a.activity_date) - julianday(s.signup_date) > 30;
        """).strip(),
    },
    {
        "step_name": "retention_count",
        "description": "Pass through the retained user IDs (so the next step can count them against cohort)",
        # BUG: uses COUNT(*) returning one row with a count — next step can't divide correctly
        "sql": "SELECT COUNT(*) AS retained_users FROM step2;",
    },
    {
        "step_name": "retention_rate",
        "description": "Compute retention rate as retained users / cohort size",
        # BUG: uses hardcoded wrong denominator 3 and reads from wrong step
        "sql": textwrap.dedent("""
            SELECT
                (SELECT COUNT(*) FROM step3) * 1.0 / 3 AS retention_rate;
        """).strip(),
    },
]

RETENTION_CORRECT_PIPELINE = [
    "SELECT user_id, signup_date FROM signups WHERE signup_date = '2024-01-01';",
    textwrap.dedent("""
        SELECT DISTINCT a.user_id
        FROM activity a
        JOIN step1 s ON a.user_id = s.user_id
        WHERE julianday(a.activity_date) - julianday(s.signup_date) <= 30;
    """).strip(),
    # step3: keep rows (not aggregated) so step4 can count them properly
    "SELECT user_id FROM step2;",
    textwrap.dedent("""
        SELECT
            COUNT(DISTINCT user_id) * 1.0 /
            (SELECT COUNT(*) FROM step1) AS retention_rate
        FROM step3;
    """).strip(),
]

RETENTION_EXPECTED_FINAL = [{"retention_rate": 0.6}]


# ---------------------------------------------------------------------------
# Task 3: Full Analytics Dashboard (Hard)
# ---------------------------------------------------------------------------

DASHBOARD_SCHEMA = textwrap.dedent("""
    CREATE TABLE IF NOT EXISTS users (
        user_id     INTEGER PRIMARY KEY,
        signup_date TEXT
    );
    CREATE TABLE IF NOT EXISTS events (
        event_id    INTEGER PRIMARY KEY,
        user_id     INTEGER,
        event_date  TEXT,
        revenue     REAL DEFAULT 0.0
    );
""")

DASHBOARD_USERS = [
    (1,'2024-01-01'),(2,'2024-01-01'),(3,'2024-01-01'),(4,'2024-01-01'),(5,'2024-01-01'),
    (6,'2024-01-08'),(7,'2024-01-08'),(8,'2024-01-08'),
    (9,'2024-01-15'),(10,'2024-01-15'),
]

DASHBOARD_EVENTS = [
    # Week 1 (Jan 1-7): users 1-5 active, some revenue
    (1,1,'2024-01-02',50.0),(2,2,'2024-01-03',30.0),(3,3,'2024-01-04',0.0),
    (4,4,'2024-01-05',20.0),(5,5,'2024-01-06',0.0),
    # Week 2 (Jan 8-14): users 1,2,6,7 active
    (6,1,'2024-01-09',40.0),(7,2,'2024-01-10',0.0),(8,6,'2024-01-11',60.0),
    (9,7,'2024-01-12',0.0),
    # Week 3 (Jan 15-21): users 1,3,9,10 active
    (10,1,'2024-01-16',25.0),(11,3,'2024-01-17',0.0),(12,9,'2024-01-18',80.0),
    (13,10,'2024-01-19',0.0),
    # Week 4 (Jan 22-28): users 2,6,9 active
    (14,2,'2024-01-23',35.0),(15,6,'2024-01-24',0.0),(16,9,'2024-01-25',45.0),
]

DASHBOARD_BROKEN_PIPELINE = [
    {
        "step_name": "total_revenue",
        "description": "Sum all revenue from events",
        # BUG: uses AVG instead of SUM
        "sql": "SELECT AVG(revenue) AS total_revenue FROM events;",
    },
    {
        "step_name": "dau_by_date",
        "description": "Count distinct active users per day",
        # BUG: uses COUNT(*) instead of COUNT(DISTINCT user_id)
        "sql": "SELECT event_date, COUNT(*) AS dau FROM events GROUP BY event_date;",
    },
    {
        "step_name": "wau_by_week",
        "description": "Count distinct active users per ISO week",
        # BUG: groups by event_date instead of week
        "sql": textwrap.dedent("""
            SELECT
                strftime('%Y-W%W', event_date) AS week,
                COUNT(DISTINCT user_id) AS wau
            FROM events
            GROUP BY event_date;
        """).strip(),
    },
    {
        "step_name": "retained_week2",
        "description": "Users from week-1 who were also active in week 2",
        # BUG: OR instead of AND — returns union instead of intersection
        "sql": textwrap.dedent("""
            SELECT DISTINCT e1.user_id
            FROM events e1
            WHERE (strftime('%W', e1.event_date) = '01'
               OR strftime('%W', e1.event_date) = '02');
        """).strip(),
    },
    {
        "step_name": "week1_retention_rate",
        "description": "Retention rate: week-1 users seen in week-2 / total week-1 users",
        # BUG: divides by total users not week-1 users
        "sql": textwrap.dedent("""
            SELECT
                (SELECT COUNT(*) FROM step4) * 1.0 /
                (SELECT COUNT(DISTINCT user_id) FROM events) AS week1_retention_rate;
        """).strip(),
    },
]

DASHBOARD_CORRECT_PIPELINE = [
    "SELECT SUM(revenue) AS total_revenue FROM events;",
    "SELECT event_date, COUNT(DISTINCT user_id) AS dau FROM events GROUP BY event_date;",
    textwrap.dedent("""
        SELECT
            strftime('%Y-W%W', event_date) AS week,
            COUNT(DISTINCT user_id) AS wau
        FROM events
        GROUP BY week;
    """).strip(),
    textwrap.dedent("""
        SELECT DISTINCT e1.user_id
        FROM events e1
        WHERE strftime('%W', e1.event_date) = '01'
          AND e1.user_id IN (
              SELECT DISTINCT user_id FROM events
              WHERE strftime('%W', event_date) = '02'
          );
    """).strip(),
    textwrap.dedent("""
        SELECT
            (SELECT COUNT(*) FROM step4) * 1.0 /
            (SELECT COUNT(DISTINCT user_id) FROM events WHERE strftime('%W', event_date) = '01')
            AS week1_retention_rate;
    """).strip(),
]

DASHBOARD_EXPECTED_FINAL = [{"week1_retention_rate": 0.4}]

# Expected intermediate results used to score partial correctness per step
DASHBOARD_EXPECTED_PER_STEP = [
    [{"total_revenue": 385.0}],
    None,   # DAU: multi-row, checked structurally
    None,   # WAU: multi-row, checked structurally
    None,   # retained: set of user_ids, checked by count
    [{"week1_retention_rate": 0.4}],
]


# ---------------------------------------------------------------------------
# Task registry
# ---------------------------------------------------------------------------

TASKS = {
    "revenue_pipeline": {
        "schema": REVENUE_SCHEMA,
        "tables": {
            "orders": ("order_id, user_id, amount, status, order_date", REVENUE_DATA),
        },
        "broken_pipeline": REVENUE_BROKEN_PIPELINE,
        "correct_pipeline": REVENUE_CORRECT_PIPELINE,
        "expected_final": REVENUE_EXPECTED_FINAL,
        "description": (
            "Fix a 3-step SQL pipeline that computes monthly revenue. "
            "The pipeline reads from an 'orders' table and should produce "
            "the total revenue per month for completed orders only."
        ),
        "difficulty": "easy",
    },
    "user_retention_pipeline": {
        "schema": RETENTION_SCHEMA,
        "tables": {
            "signups": ("user_id, signup_date", RETENTION_SIGNUPS),
            "activity": ("user_id, activity_date", RETENTION_ACTIVITY),
        },
        "broken_pipeline": RETENTION_BROKEN_PIPELINE,
        "correct_pipeline": RETENTION_CORRECT_PIPELINE,
        "expected_final": RETENTION_EXPECTED_FINAL,
        "description": (
            "Fix a 4-step SQL pipeline computing 30-day retention for the "
            "2024-01-01 signup cohort. Each step builds on the previous via "
            "step1, step2, ... CTEs/views."
        ),
        "difficulty": "medium",
    },
    "full_analytics_dashboard": {
        "schema": DASHBOARD_SCHEMA,
        "tables": {
            "users":  ("user_id, signup_date", DASHBOARD_USERS),
            "events": ("event_id, user_id, event_date, revenue", DASHBOARD_EVENTS),
        },
        "broken_pipeline": DASHBOARD_BROKEN_PIPELINE,
        "correct_pipeline": DASHBOARD_CORRECT_PIPELINE,
        "expected_final": DASHBOARD_EXPECTED_FINAL,
        "description": (
            "Fix a 5-step SQL pipeline computing total revenue, DAU, WAU, "
            "week-1 retained users, and week-1 retention rate. Multiple "
            "compounding bugs across steps — fixing them in order matters."
        ),
        "difficulty": "hard",
    },
}


# ---------------------------------------------------------------------------
# Environment class
# ---------------------------------------------------------------------------

class SQLAnalyticsEnvironment:
    """
    OpenEnv-compatible environment for SQL Analytics Pipeline Debugging.

    Each episode:
      reset()  → agent sees the broken pipeline + expected outputs
      step()   → agent submits fixes; env runs them and returns new observations
    """

    MAX_STEPS = 10

    def __init__(self, task_name: str = "revenue_pipeline"):
        if task_name not in TASKS:
            raise ValueError(f"Unknown task: {task_name!r}. Choose from {list(TASKS)}")
        self.task_name = task_name
        self._task = TASKS[task_name]
        self._conn: Optional[sqlite3.Connection] = None
        self._current_sqls: List[str] = []
        self._steps_taken: int = 0
        self._done: bool = False

    # -----------------------------------------------------------------------
    # Internal helpers
    # -----------------------------------------------------------------------

    def _build_db(self) -> sqlite3.Connection:
        """Create an in-memory SQLite database with task data."""
        conn = sqlite3.connect(":memory:")
        conn.execute("PRAGMA foreign_keys = ON")
        for stmt in self._task["schema"].strip().split(";"):
            stmt = stmt.strip()
            if stmt:
                conn.execute(stmt)
        for table_name, (cols, rows) in self._task["tables"].items():
            placeholders = ",".join("?" * len(cols.split(",")))
            conn.executemany(
                f"INSERT INTO {table_name} ({cols}) VALUES ({placeholders})", rows
            )
        conn.commit()
        return conn

    def _execute_pipeline(self, sqls: List[str]) -> List[Tuple[Optional[List[Dict]], Optional[str]]]:
        """
        Run a pipeline sequentially.  Each step's output is materialised as a
        temporary table named step1, step2, … so the next step can reference it.
        Returns list of (rows | None, error | None) per step.
        """
        conn = self._build_db()
        results = []
        for idx, sql in enumerate(sqls):
            rows, err = _run_sql(conn, sql)
            results.append((rows, err))
            if err:
                # Can't create view if query failed; subsequent steps will also fail
                break
            # Materialise result as a temp table stepN (1-indexed)
            step_name = f"step{idx + 1}"
            try:
                conn.execute(f"DROP TABLE IF EXISTS {step_name}")
                if rows:
                    cols = list(rows[0].keys())
                    col_defs = ", ".join(f'"{c}" TEXT' for c in cols)
                    conn.execute(f"CREATE TEMP TABLE {step_name} ({col_defs})")
                    placeholders = ",".join("?" * len(cols))
                    conn.executemany(
                        f"INSERT INTO {step_name} VALUES ({placeholders})",
                        [[str(r[c]) for c in cols] for r in rows],
                    )
                    conn.commit()
            except Exception:
                pass  # best-effort materialisation
        return results

    def _score_pipeline(self, sqls: List[str]) -> Tuple[float, List[bool], List[Tuple]]:
        """
        Run the pipeline and score each step.
        Returns (overall_score, per_step_correct, per_step_results).
        """
        correct_pipeline = self._task["correct_pipeline"]
        expected_final = self._task["expected_final"]
        n = len(correct_pipeline)

        results = self._execute_pipeline(sqls)
        per_step_correct = [False] * n

        # Run the reference pipeline to get ground-truth intermediate results
        ref_results = self._execute_pipeline(correct_pipeline)

        for i in range(min(len(results), n)):
            actual_rows, err = results[i]
            ref_rows, _ = ref_results[i]
            if actual_rows is not None and ref_rows is not None:
                per_step_correct[i] = _rows_match(actual_rows, ref_rows)

        steps_correct = sum(per_step_correct)
        correctness_score = steps_correct / n

        # Efficiency bonus: solved faster → tiny bonus (max 0.05)
        efficiency_bonus = max(0.0, 0.05 * (1.0 - self._steps_taken / self.MAX_STEPS))

        # Penalty for syntax errors in submitted queries
        error_count = sum(1 for _, err in results if err is not None)
        penalty = 0.05 * error_count

        total = min(1.0, max(0.0, correctness_score + efficiency_bonus - penalty))
        return total, per_step_correct, results

    def _build_observation(
        self,
        sqls: List[str],
        per_step_correct: List[bool],
        results: List[Tuple],
        score: float,
    ) -> SQLAnalyticsObservation:
        broken = self._task["broken_pipeline"]
        steps = []
        for i, (step_def, sql) in enumerate(zip(broken, sqls)):
            rows, err = results[i] if i < len(results) else (None, "upstream step failed")
            steps.append(
                PipelineStep(
                    step_index=i,
                    step_name=step_def["step_name"],
                    description=step_def["description"],
                    current_sql=sql,
                    result_preview=rows[:5] if rows else None,
                    error_message=err,
                    is_correct=per_step_correct[i],
                )
            )

        hint = None
        if self._steps_taken >= 3 and score < 0.5:
            hint = (
                "Hint: Check the WHERE clauses carefully — "
                "look for inverted conditions (!=  vs =, > vs <=). "
                "Also verify that each step references the correct previous step table (step1, step2, …)."
            )

        return SQLAnalyticsObservation(
            task_name=self.task_name,
            task_description=self._task["description"],
            pipeline_steps=steps,
            expected_final_output={
                "description": "The final pipeline step must produce these rows exactly",
                "rows": self._task["expected_final"],
            },
            current_score=score,
            steps_taken=self._steps_taken,
            max_steps=self.MAX_STEPS,
            hint=hint,
        )

    # -----------------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------------

    def reset(self) -> SQLAnalyticsObservation:
        """Start a new episode with the broken pipeline."""
        self._current_sqls = [s["sql"] for s in self._task["broken_pipeline"]]
        self._steps_taken = 0
        self._done = False

        _, per_step_correct, results = self._score_pipeline(self._current_sqls)
        score = sum(per_step_correct) / len(per_step_correct)
        return self._build_observation(self._current_sqls, per_step_correct, results, score)

    def step(
        self, action: SQLAnalyticsAction
    ) -> Tuple[SQLAnalyticsObservation, float, bool, Dict]:
        """Apply a set of query fixes and return (observation, reward, done, info)."""
        if self._done:
            raise RuntimeError("Episode is done. Call reset() to start a new episode.")

        self._steps_taken += 1

        # Apply fixes
        new_sqls = list(self._current_sqls)
        for fix in action.fixes:
            if 0 <= fix.step_index < len(new_sqls):
                new_sqls[fix.step_index] = fix.sql
        self._current_sqls = new_sqls

        score, per_step_correct, results = self._score_pipeline(self._current_sqls)

        all_correct = all(per_step_correct)
        self._done = all_correct or (self._steps_taken >= self.MAX_STEPS)

        obs = self._build_observation(self._current_sqls, per_step_correct, results, score)

        info = {
            "steps_correct": sum(per_step_correct),
            "total_steps": len(per_step_correct),
            "all_correct": all_correct,
        }
        return obs, score, self._done, info

    def state(self) -> SQLAnalyticsState:
        return SQLAnalyticsState(
            task_name=self.task_name,
            steps_taken=self._steps_taken,
            max_steps=self.MAX_STEPS,
            current_score=0.0,  # Will be updated by caller
            done=self._done,
            pipeline_length=len(self._task["broken_pipeline"]),
        )

    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None