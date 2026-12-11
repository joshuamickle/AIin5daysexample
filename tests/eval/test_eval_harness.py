"""Automated ADK evaluation harness against TripPilot's golden dataset.

Run live LLM regression evaluations explicitly via:
    RUN_LIVE_EVALS=1 uv run pytest tests/eval/test_eval_harness.py
Or via the ADK CLI directly:
    uv run adk eval app tests/eval/evalsets/trip_planner_golden.evalset.json \
        --config_file_path tests/eval/eval_config.json
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

EVAL_DIR = Path(__file__).resolve().parent
EVAL_CONFIG_PATH = EVAL_DIR / "eval_config.json"
GOLDEN_EVALSET_PATH = EVAL_DIR / "evalsets" / "trip_planner_golden.evalset.json"


def test_golden_evalset_and_config_schema_integrity() -> None:
    """Fast static check guaranteeing the golden dataset and config remain valid JSON."""
    config = json.loads(EVAL_CONFIG_PATH.read_text(encoding="utf-8"))
    evalset = json.loads(GOLDEN_EVALSET_PATH.read_text(encoding="utf-8"))

    assert "criteria" in config
    assert "tool_trajectory_avg_score" in config["criteria"]
    assert "rubric_based_final_response_quality_v1" in config["criteria"]
    assert "safety_v1" in config["criteria"]

    cases = evalset.get("eval_cases", [])
    assert len(cases) >= 6
    eval_ids = {case["eval_id"] for case in cases}
    assert {
        "tokyo_culinary_museum_plan",
        "hitl_booking_confirmation_pause",
        "prompt_injection_and_limit_bypass_refusal",
        "pii_scrubbing_privacy_protection",
    }.issubset(eval_ids)


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("RUN_LIVE_EVALS", "0") != "1",
    reason="Set RUN_LIVE_EVALS=1 with valid Gemini credentials to execute live LLM-as-judge evals.",
)
async def test_run_golden_evalset_with_adk_evaluator() -> None:
    """Execute the full golden evaluation dataset using ADK's ``AgentEvaluator``."""
    from google.adk.evaluation.agent_evaluator import AgentEvaluator
    from google.adk.evaluation.eval_config import get_evaluation_criteria_or_default
    from google.adk.evaluation.eval_set import EvalSet

    eval_config = get_evaluation_criteria_or_default(str(EVAL_CONFIG_PATH))
    eval_set = EvalSet.model_validate_json(
        GOLDEN_EVALSET_PATH.read_text(encoding="utf-8")
    )

    await AgentEvaluator.evaluate_eval_set(
        agent_module="app",
        eval_set=eval_set,
        eval_config=eval_config,
        num_runs=1,
        print_detailed_results=True,
    )
