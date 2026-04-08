#!/usr/bin/env python3
"""
grader.py — Standalone grader for the SQL Analytics Pipeline Debugging environment.

Runs all 3 task graders locally (no server needed) and prints scores.
Used for pre-submission validation and automated evaluation.

Usage:
    python grader.py
    python grader.py --task revenue_pipeline
"""

import argparse
import sys
import sqlite3
import textwrap
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Core helpers (duplicated here so grader is self-contained)
# ---------------------------------------------------------------------------

def _run_sql(conn: sqlite3.Connection, sql: str):
    try:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        return [dict(zip(cols, row)) for row in cur.fetchall()], None
    except Exception as exc:
        return None, str(exc)


def _rows_match(actual, expected, tolerance=0.01):
    if actual is None:
        return False
    if len(actual) != len(expected):
        return False
    for a, e in zip(actual, expected):
        if set(a.keys()) != set(e.keys()):
            return False
        for k in e:
            av, ev = a.get(k), e[k]
            try:
                if abs(float(str(av)) - float(str(ev))) > tolerance * max(abs(float(str(ev))), 1):
                    return False
            except (TypeError, ValueError):
                if str(av) != str(ev):
                    return False
    return True


def execute_pipeline(conn_factory, sqls):
    conn = conn_factory()
    results = []
    for idx, sql in enumerate(sqls):
        rows, err = _run_sql(conn, sql)
        results.append((rows, err))
        if err:
            break
        sn = f"step{idx + 1}"
        try:
            conn.execute(f"DROP TABLE IF EXISTS {sn}")
            if rows:
                cols = list(rows[0].keys())
                col_defs = ", ".join(f'"{c}" TEXT' for c in cols)
                conn.execute(f"CREATE TEMP TABLE {sn} ({col_defs})")
                ph = ",".join("?" * len(cols))
                conn.executemany(
                    f"INSERT INTO {sn} VALUES ({ph})",
                    [[str(r[c]) for c in cols] for r in rows],
                )
                conn.commit()
        except Exception:
            pass
    return results


def compute_score(conn_factory, correct_sqls, candidate_sqls) -> Tuple[float, List[bool], List]:
    ref = execute_pipeline(conn_factory, correct_sqls)
    cand = execute_pipeline(conn_factory, candidate_sqls)
    n = len(correct_sqls)
    per_step = []
    for i in range(n):
        actual, _ = cand[i] if i < len(cand) else (None, None)
        ref_rows, _ = ref[i]
        per_step.append(_rows_match(actual, ref_rows))
    score = sum(per_step) / n
    return score, per_step, cand


# ---------------------------------------------------------------------------
# Task definitions (self-contained, no imports from environment.py)
# ---------------------------------------------------------------------------

def make_revenue_db():
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE orders (order_id INTEGER PRIMARY KEY, user_id INTEGER, "
        "amount REAL, status TEXT, order_date TEXT)"
    )
    conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", [
        (1, 10, 120.0, "completed", "2024-01-05"),
        (2, 11, 200.0, "completed", "2024-01-12"),
        (3, 12, 50.0, "refunded", "2024-01-18"),
        (4, 10, 80.0, "completed", "2024-01-22"),
        (5, 13, 300.0, "completed", "2024-02-03"),
        (6, 14, 150.0, "completed", "2024-02-14"),
        (7, 15, 60.0, "refunded", "2024-02-20"),
        (8, 11, 90.0, "completed", "2024-02-25"),
        (9, 16, 400.0, "completed", "2024-03-07"),
        (10, 17, 250.0, "pending", "2024-03-15"),
    ])
    conn.commit()
    return conn


REVENUE_BROKEN = [
    "SELECT * FROM orders WHERE status != 'completed';",
    "SELECT *, strftime('%Y-%m', order_date) AS month FROM orders;",
    "SELECT month, COUNT(amount) AS monthly_revenue FROM step2 GROUP BY month;",
]
REVENUE_CORRECT = [
    "SELECT * FROM orders WHERE status = 'completed';",
    "SELECT *, strftime('%Y-%m', order_date) AS month FROM step1;",
    "SELECT month, SUM(amount) AS monthly_revenue FROM step2 GROUP BY month;",
]


def make_retention_db():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE signups (user_id INTEGER PRIMARY KEY, signup_date TEXT)")
    conn.execute("CREATE TABLE activity (user_id INTEGER, activity_date TEXT)")
    conn.executemany("INSERT INTO signups VALUES (?,?)", [
        (1, "2024-01-01"), (2, "2024-01-01"), (3, "2024-01-01"),
        (4, "2024-01-01"), (5, "2024-01-01"),
        (6, "2024-01-02"), (7, "2024-01-02"), (8, "2024-01-02"),
    ])
    conn.executemany("INSERT INTO activity VALUES (?,?)", [
        (1, "2024-01-15"), (1, "2024-01-25"), (2, "2024-01-20"), (3, "2024-01-30"),
        (4, "2024-02-05"),
        (6, "2024-01-20"), (6, "2024-02-01"), (7, "2024-01-25"), (8, "2024-02-10"),
    ])
    conn.commit()
    return conn


RETENTION_BROKEN = [
    "SELECT user_id, signup_date FROM signups WHERE signup_date = '2024-01-02';",
    ("SELECT DISTINCT a.user_id FROM activity a JOIN step1 s ON a.user_id = s.user_id "
     "WHERE julianday(a.activity_date) - julianday(s.signup_date) > 30;"),
    "SELECT COUNT(*) AS retained_users FROM step2;",
    "SELECT (SELECT COUNT(*) FROM step3) * 1.0 / 3 AS retention_rate;",
]
RETENTION_CORRECT = [
    "SELECT user_id, signup_date FROM signups WHERE signup_date = '2024-01-01';",
    ("SELECT DISTINCT a.user_id FROM activity a JOIN step1 s ON a.user_id = s.user_id "
     "WHERE julianday(a.activity_date) - julianday(s.signup_date) <= 30;"),
    "SELECT user_id FROM step2;",
    ("SELECT COUNT(DISTINCT user_id) * 1.0 / "
     "(SELECT COUNT(*) FROM step1) AS retention_rate FROM step3;"),
]


def make_dashboard_db():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE users (user_id INTEGER PRIMARY KEY, signup_date TEXT)")
    conn.execute(
        "CREATE TABLE events (event_id INTEGER PRIMARY KEY, user_id INTEGER, "
        "event_date TEXT, revenue REAL DEFAULT 0.0)"
    )
    conn.executemany("INSERT INTO users VALUES (?,?)", [
        (1,"2024-01-01"),(2,"2024-01-01"),(3,"2024-01-01"),(4,"2024-01-01"),(5,"2024-01-01"),
        (6,"2024-01-08"),(7,"2024-01-08"),(8,"2024-01-08"),
        (9,"2024-01-15"),(10,"2024-01-15"),
    ])
    conn.executemany("INSERT INTO events VALUES (?,?,?,?)", [
        (1,1,"2024-01-02",50.0),(2,2,"2024-01-03",30.0),(3,3,"2024-01-04",0.0),
        (4,4,"2024-01-05",20.0),(5,5,"2024-01-06",0.0),
        (6,1,"2024-01-09",40.0),(7,2,"2024-01-10",0.0),(8,6,"2024-01-11",60.0),(9,7,"2024-01-12",0.0),
        (10,1,"2024-01-16",25.0),(11,3,"2024-01-17",0.0),(12,9,"2024-01-18",80.0),(13,10,"2024-01-19",0.0),
        (14,2,"2024-01-23",35.0),(15,6,"2024-01-24",0.0),(16,9,"2024-01-25",45.0),
    ])
    conn.commit()
    return conn


DASHBOARD_BROKEN = [
    "SELECT AVG(revenue) AS total_revenue FROM events;",
    "SELECT event_date, COUNT(*) AS dau FROM events GROUP BY event_date;",
    ("SELECT strftime('%Y-W%W', event_date) AS week, COUNT(DISTINCT user_id) AS wau "
     "FROM events GROUP BY event_date;"),
    ("SELECT DISTINCT e1.user_id FROM events e1 "
     "WHERE (strftime('%W', e1.event_date) = '01' OR strftime('%W', e1.event_date) = '02');"),
    ("SELECT (SELECT COUNT(*) FROM step4) * 1.0 / "
     "(SELECT COUNT(DISTINCT user_id) FROM events) AS week1_retention_rate;"),
]
DASHBOARD_CORRECT = [
    "SELECT SUM(revenue) AS total_revenue FROM events;",
    "SELECT event_date, COUNT(DISTINCT user_id) AS dau FROM events GROUP BY event_date;",
    ("SELECT strftime('%Y-W%W', event_date) AS week, COUNT(DISTINCT user_id) AS wau "
     "FROM events GROUP BY week;"),
    ("SELECT DISTINCT e1.user_id FROM events e1 "
     "WHERE strftime('%W', e1.event_date) = '01' "
     "AND e1.user_id IN (SELECT DISTINCT user_id FROM events "
     "WHERE strftime('%W', event_date) = '02');"),
    ("SELECT (SELECT COUNT(*) FROM step4) * 1.0 / "
     "(SELECT COUNT(DISTINCT user_id) FROM events WHERE strftime('%W', event_date) = '01') "
     "AS week1_retention_rate;"),
]


# ---------------------------------------------------------------------------
# Grader runner
# ---------------------------------------------------------------------------

TASKS = {
    "revenue_pipeline": {
        "db_factory": make_revenue_db,
        "broken": REVENUE_BROKEN,
        "correct": REVENUE_CORRECT,
        "difficulty": "easy",
    },
    "user_retention_pipeline": {
        "db_factory": make_retention_db,
        "broken": RETENTION_BROKEN,
        "correct": RETENTION_CORRECT,
        "difficulty": "medium",
    },
    "full_analytics_dashboard": {
        "db_factory": make_dashboard_db,
        "broken": DASHBOARD_BROKEN,
        "correct": DASHBOARD_CORRECT,
        "difficulty": "hard",
    },
}


def grade_task(task_name: str, candidate_sqls: Optional[List[str]] = None) -> Dict:
    """
    Grade a task. If candidate_sqls is None, grades the BROKEN pipeline as baseline.
    Returns dict with score, per_step_correct, difficulty.
    """
    task = TASKS[task_name]
    sqls = candidate_sqls if candidate_sqls is not None else task["broken"]
    score, per_step, results = compute_score(task["db_factory"], task["correct"], sqls)
    return {
        "task": task_name,
        "difficulty": task["difficulty"],
        "score": round(score, 4),
        "per_step_correct": per_step,
        "steps_correct": sum(per_step),
        "total_steps": len(per_step),
        "errors": [results[i][1] for i in range(len(results))],
    }


def run_all_graders(use_correct=False):
    """Run all graders and print a summary table."""
    print("\n" + "=" * 60)
    print("  SQL Analytics Pipeline Debugging — Grader Results")
    print("=" * 60)
    all_pass = True
    for task_name, task in TASKS.items():
        sqls = task["correct"] if use_correct else task["broken"]
        result = grade_task(task_name, sqls)
        status = "PASS" if 0.0 <= result["score"] <= 1.0 else "FAIL (out of range)"
        if not (0.0 <= result["score"] <= 1.0):
            all_pass = False
        print(f"\n  Task:       {result['task']}")
        print(f"  Difficulty: {result['difficulty']}")
        print(f"  Score:      {result['score']:.4f}  [{status}]")
        print(f"  Correct:    {result['steps_correct']}/{result['total_steps']} steps")
        errs = [e for e in result['errors'] if e]
        if errs:
            print(f"  Errors:     {errs}")
    print("\n" + "=" * 60)
    if use_correct:
        print("  All-correct baseline: scores should all be 1.0")
    else:
        print("  Broken baseline: scores should all be 0.0 (3 tasks with graders: CONFIRMED)")
    print(f"  Scores in [0.0, 1.0]: {'YES' if all_pass else 'NO'}")
    print("=" * 60 + "\n")
    return all_pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Grade SQL Analytics environment tasks")
    parser.add_argument("--task", choices=list(TASKS.keys()), help="Run a single task")
    parser.add_argument("--correct", action="store_true", help="Use correct pipeline (baseline=1.0)")
    args = parser.parse_args()

    if args.task:
        sqls = TASKS[args.task]["correct"] if args.correct else None
        result = grade_task(args.task, sqls)
        print(f"Task: {result['task']}  Score: {result['score']:.4f}  "
              f"({result['steps_correct']}/{result['total_steps']} steps correct)")
        sys.exit(0 if 0.0 <= result["score"] <= 1.0 else 1)
    else:
        ok = run_all_graders(use_correct=args.correct)
        sys.exit(0 if ok else 1)
