"""Verify Wave 3 Agentic AI governance, kill switch, call-site & guardrail registers."""

import asyncio
import json
from pathlib import Path

from clashbolt.model_planner import (
    PROMPT_TEMPLATE,
    PROMPT_TEMPLATE_SHA256,
    ai_runtime_status,
    check_evaluation_freshness,
    is_ai_disabled,
    propose_model_plan,
    set_ai_disabled,
)

ROOT = Path(__file__).resolve().parents[2]


def test_call_sites_guardrails_and_boundary_docs_match_code():
    call_sites = json.loads((ROOT / "docs/AI_CALL_SITES.json").read_text(encoding="utf-8"))
    guardrails = json.loads((ROOT / "docs/GUARDRAIL_REGISTER.json").read_text(encoding="utf-8"))
    boundary_md = (ROOT / "docs/AI_OUTBOUND_DATA_BOUNDARY.md").read_text(encoding="utf-8")

    assert call_sites["ai_enabled_by_default"] is False
    assert call_sites["external_providers_permitted"] is False
    assert len(call_sites["call_sites"]) >= 1
    assert any(c["route"] == "POST /api/agent/plans/model" for c in call_sites["call_sites"])
    assert len(guardrails["guardrails"]) >= 6
    assert "allowlist" in boundary_md.lower()


def test_prompt_template_versioned_and_digest_invalidation_works(monkeypatch):
    assert PROMPT_TEMPLATE["version"] == "local-inventory-plan-v1"
    assert len(PROMPT_TEMPLATE_SHA256) == 64

    fresh = check_evaluation_freshness(
        PROMPT_TEMPLATE_SHA256,
        recorded_model_digest="a" * 64,
        current_model_digest="a" * 64,
    )
    assert fresh["evaluation_stale"] is False
    assert fresh["reasons"] == []

    stale_tpl = check_evaluation_freshness("0" * 64)
    assert stale_tpl["evaluation_stale"] is True
    assert "PROMPT_TEMPLATE_CHANGED" in stale_tpl["reasons"]

    stale_model = check_evaluation_freshness(
        PROMPT_TEMPLATE_SHA256,
        recorded_model_digest="a" * 64,
        current_model_digest="b" * 64,
    )
    assert stale_model["evaluation_stale"] is True
    assert "MODEL_DIGEST_CHANGED" in stale_model["reasons"]


def test_kill_switch_env_and_runtime_disable_ai_without_network(monkeypatch):
    set_ai_disabled(False)
    monkeypatch.delenv("CLASHBOLT_AI_DISABLED", raising=False)
    assert not is_ai_disabled()

    monkeypatch.setenv("CLASHBOLT_AI_DISABLED", "1")
    assert is_ai_disabled()
    status = ai_runtime_status()
    assert status["kill_switch_active"] is True
    assert status["ai_enabled_by_default"] is False

    monkeypatch.setenv("CLASHBOLT_LOCAL_MODEL", "local-model")
    res_env = asyncio.run(propose_model_plan("racy"))
    assert res_env["model_status"] == "AI_KILL_SWITCH_DISABLED"
    assert res_env["planner_kind"] == "DETERMINISTIC_FALLBACK"

    monkeypatch.delenv("CLASHBOLT_AI_DISABLED")
    toggled = set_ai_disabled(True)
    assert toggled["runtime_disabled"] is True
    try:
        res_rt = asyncio.run(propose_model_plan("locked"))
        assert res_rt["model_status"] == "AI_KILL_SWITCH_DISABLED"
    finally:
        set_ai_disabled(False)
