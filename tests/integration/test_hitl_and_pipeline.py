"""Integration tests verifying ADK App wiring, multi-agent hierarchy, plugins, and HITL config.

Execute via: ``uv run pytest tests/integration/test_hitl_and_pipeline.py``
"""

from __future__ import annotations

import pytest


def test_adk_app_wiring_compaction_plugins_and_resumability() -> None:
    pytest.importorskip("google.adk")
    from app.agent import create_app

    adk_app = create_app()
    assert adk_app.name == "app"
    assert adk_app.resumability_config is not None
    assert adk_app.resumability_config.is_resumable is True
    assert adk_app.events_compaction_config is not None
    assert adk_app.context_cache_config is not None

    plugin_names = {p.name for p in adk_app.plugins}
    assert {
        "global_instruction",
        "policy_and_safety_guardrail",
        "strategic_model_router",
        "intent_outcome_observability",
    }.issubset(plugin_names)


def test_multi_agent_orchestration_hierarchy_and_model_routing() -> None:
    pytest.importorskip("google.adk")
    from google.adk.agents import LoopAgent, ParallelAgent, SequentialAgent

    from app.agent import root_agent

    assert root_agent.name == "trip_coordinator"
    sub_by_name = {agent.name: agent for agent in root_agent.sub_agents}
    assert "trip_planning_pipeline" in sub_by_name
    assert "booking_concierge_agent" in sub_by_name

    pipeline = sub_by_name["trip_planning_pipeline"]
    assert isinstance(pipeline, SequentialAgent)
    assert isinstance(pipeline.sub_agents[0], ParallelAgent)
    assert len(pipeline.sub_agents[0].sub_agents) == 3
    assert pipeline.sub_agents[1].name == "itinerary_architect_agent"
    assert "pro" in str(pipeline.sub_agents[1].model).lower()
    assert isinstance(pipeline.sub_agents[2], LoopAgent)
