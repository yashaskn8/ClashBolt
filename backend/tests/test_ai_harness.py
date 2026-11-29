"""Verify AI harness controls: role separation, digest pin, redaction, budget, replay."""

import asyncio
import json

import httpx
from clashbolt.model_planner import (
    MAX_CONTEXT_TOKENS,
    PROMPT_TEMPLATE_SHA256,
    estimate_tokens,
    propose_model_plan,
    redact_outbound_payload,
    replay_model_plan,
    set_ai_disabled,
)


def test_outbound_redaction_allowlist_drops_unallowed_keys_and_scrubs_secrets():
    raw = {
        "contract": "local-inventory-plan-v1",
        "fixture_variant": "racy",
        "target_revision": "inventory-demo-v1",
        "leaked_dsn": "postgresql://user:supersecret@127.0.0.1:5432/prod",
        "nested": [{"url": "https://internal/secret"}],
        "possible_schedules": ["overlap", "postgresql://db:pw@host/db"],
    }
    cleaned = redact_outbound_payload(raw)
    assert "leaked_dsn" not in cleaned
    assert "nested" not in cleaned
    assert cleaned["contract"] == "local-inventory-plan-v1"
    assert cleaned["possible_schedules"][1] == "[REDACTED]"


def test_role_separation_model_digest_pinning_and_telemetry(monkeypatch):
    set_ai_disabled(False)
    monkeypatch.delenv("CLASHBOLT_AI_DISABLED", raising=False)
    monkeypatch.setenv("CLASHBOLT_LOCAL_MODEL", "pinned-qwen")
    digest = "c" * 64
    monkeypatch.setenv("CLASHBOLT_LOCAL_MODEL_DIGEST", digest)

    sent: list[dict] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model_digest": digest,
                "response": json.dumps({
                    "schedule": "overlap",
                    "conflict_edge": "shared.inventory",
                    "reason": "Inspect interleaved stock read-then-commit hazard",
                    "information_gain": 0.9,
                }),
                "eval_count": 21,
            },
        )

    plan = asyncio.run(propose_model_plan("racy", transport=httpx.MockTransport(ok_handler)))
    assert plan["model_status"] == "VALIDATED_PROPOSAL"
    assert plan["model_digest_pinned"] is True
    assert "system" in sent[0] and "prompt" in sent[0]
    assert sent[0]["system"] != sent[0]["prompt"]
    assert plan["telemetry"]["estimated_cost_usd"] is None
    assert plan["telemetry"]["prompt_logged"] is False
    assert plan["attribution"]["prompt_template_sha256"] == PROMPT_TEMPLATE_SHA256

    mismatch_transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200,
            json={
                "model_digest": "d" * 64,
                "response": json.dumps({
                    "schedule": "serial",
                    "conflict_edge": "shared.inventory",
                    "reason": "Serial execution baseline sequence verification",
                    "information_gain": 0.2,
                }),
                "eval_count": 10,
            },
        )
    )
    bad = asyncio.run(propose_model_plan("racy", transport=mismatch_transport))
    assert bad["model_status"] == "MODEL_DIGEST_MISMATCH"
    assert bad["planner_kind"] == "DETERMINISTIC_FALLBACK"


def test_context_budget_abstention_and_offline_replay(monkeypatch):
    set_ai_disabled(False)
    monkeypatch.delenv("CLASHBOLT_AI_DISABLED", raising=False)
    monkeypatch.setenv("CLASHBOLT_LOCAL_MODEL", "bounded-local")
    monkeypatch.delenv("CLASHBOLT_LOCAL_MODEL_DIGEST", raising=False)

    assert estimate_tokens("abcd") == 1
    abstained = asyncio.run(
        propose_model_plan(
            "racy",
            extra_context={"known_operations": ["op_" + ("z" * (MAX_CONTEXT_TOKENS * 8))]},
        )
    )
    assert abstained["model_status"] == "CONTEXT_TRUNCATED_ABSTAIN"
    assert abstained["context_manifest"]["truncated"] is True
    assert abstained["planner_kind"] == "DETERMINISTIC_FALLBACK"

    bundle = {
        "variant": "racy",
        "model_id": "bounded-local",
        "prompt_template_sha256": PROMPT_TEMPLATE_SHA256,
        "model_digest": None,
        "recorded_body": {
            "response": json.dumps({
                "schedule": "serial",
                "conflict_edge": "shared.inventory",
                "reason": "Replay recorded deterministic serial suggestion offline",
                "information_gain": 0.5,
            }),
            "eval_count": 9,
        },
    }
    replayed = replay_model_plan(bundle)
    assert replayed["replay_status"] == "REPRODUCED"
    assert replayed["offline_replay"] is True

    stale_bundle = {**bundle, "prompt_template_sha256": "0" * 64}
    invalidated = replay_model_plan(stale_bundle)
    assert invalidated["replay_status"] == "INVALIDATED"
    assert invalidated["evaluation_stale"] is True
