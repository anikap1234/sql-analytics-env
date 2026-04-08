"""
Typed Pydantic models for the SQL Analytics Pipeline Debugging environment.

Action:      Agent submits a list of SQL query fixes (one per pipeline step).
Observation: Agent receives the pipeline steps, current query states, error messages,
             and partial metric results so it can iterate toward correctness.
Reward:      Scalar in [0.0, 1.0] reflecting how many pipeline steps now produce
             the correct metric value, with partial credit for structural progress.
"""

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Action
# ---------------------------------------------------------------------------

class QueryFix(BaseModel):
    """A single corrected SQL query for one step in the pipeline."""
    step_index: int = Field(..., description="0-based index of the pipeline step being fixed")
    sql: str = Field(..., description="The corrected SQL query for this step")


class SQLAnalyticsAction(BaseModel):
    """Agent action: submit one or more SQL query fixes."""
    fixes: List[QueryFix] = Field(
        ...,
        description="List of query fixes. Each fix targets one pipeline step by index.",
    )


# ---------------------------------------------------------------------------
# Observation
# ---------------------------------------------------------------------------

class PipelineStep(BaseModel):
    """Describes one step in the analytics pipeline as seen by the agent."""
    step_index: int
    step_name: str = Field(..., description="Human-readable name, e.g. 'compute_monthly_revenue'")
    description: str = Field(..., description="What this step is supposed to compute")
    current_sql: str = Field(..., description="The current (possibly broken) SQL for this step")
    result_preview: Optional[List[Dict[str, Any]]] = Field(
        None, description="Up to 5 rows from running the current SQL (None if query errored)"
    )
    error_message: Optional[str] = Field(
        None, description="SQL execution error if the step failed, else None"
    )
    is_correct: bool = Field(False, description="True if this step now produces the expected output")


class SQLAnalyticsObservation(BaseModel):
    """Full observation returned to the agent after reset() or step()."""
    task_name: str
    task_description: str
    pipeline_steps: List[PipelineStep]
    expected_final_output: Dict[str, Any] = Field(
        ..., description="The target metric values the pipeline must produce"
    )
    current_score: float = Field(
        0.0, description="Fraction of pipeline steps currently correct (0.0–1.0)"
    )
    steps_taken: int = Field(0, description="Number of fix attempts so far")
    max_steps: int = Field(10, description="Maximum allowed fix attempts")
    hint: Optional[str] = Field(None, description="Optional hint after repeated failures")


# ---------------------------------------------------------------------------
# State  (episode metadata)
# ---------------------------------------------------------------------------

class SQLAnalyticsState(BaseModel):
    """Episode-level metadata."""
    task_name: str
    steps_taken: int
    max_steps: int
    current_score: float
    done: bool
    pipeline_length: int


# ---------------------------------------------------------------------------
# Reward
# ---------------------------------------------------------------------------

class SQLAnalyticsReward(BaseModel):
    """Structured reward breakdown."""
    total: float = Field(..., ge=0.0, le=1.0)
    steps_correct: int
    total_steps: int
    correctness_score: float
    efficiency_bonus: float
    penalty: float
