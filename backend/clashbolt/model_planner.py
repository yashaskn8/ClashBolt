"""Optional local model suggestions. The planner never receives tool authority.

A model chooses from two *shipped* synthetic schedules. The backend constructs
the authoritative target/revision, budget, and stop rule; model fields cannot
increase privileges, add operations, or approve an oracle.
"""

import hashlib
import json
import os
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from clashbolt.experiment import ORACLE_HASH, TARGET_ID, TARGET_REVISION
from clashbolt.planner import choose_plan

MODEL_URL = "http://127.0.0.1:11434/api/generate"
PROMPT_VERSION = "local-inventory-plan-v1"
PROMPT_TEMPLATE_PATH = Path(__file__).with_name("prompts") / "local_inventory_plan_v1.json"
DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
SECRET_PATTERNS = (
    re.compile(r"(postgresql|postgres|http|https)://[^\s\"']+", re.IGNORECASE),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]+", re.IGNORECASE),
    re.compile(r"(password|secret|token)\s*=\s*[^\s,;]+", re.IGNORECASE),
)

_AI_RUNTIME_DISABLED = False


@lru_cache(maxsize=1)
def load_prompt_template() -> tuple[dict, str]:
    """Load the versioned prompt template and compute its canonical SHA-256."""
    raw = json.loads(PROMPT_TEMPLATE_PATH.read_text(encoding="utf-8"))
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return raw, hashlib.sha256(canonical).hexdigest()


PROMPT_TEMPLATE, PROMPT_TEMPLATE_SHA256 = load_prompt_template()
MAX_CONTEXT_TOKENS = int(PROMPT_TEMPLATE.get("max_context_tokens", 512))
MAX_OUTPUT_TOKENS = int(PROMPT_TEMPLATE.get("max_output_tokens", 256))


def is_ai_disabled() -> bool:
    """Global AI kill switch controlled by env flag or runtime operator toggle."""
    env_flag = os.getenv("CLASHBOLT_AI_DISABLED", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    return env_flag or _AI_RUNTIME_DISABLED


def set_ai_disabled(disabled: bool) -> dict:
    """Toggle runtime AI kill switch and return updated status summary."""
    global _AI_RUNTIME_DISABLED
    _AI_RUNTIME_DISABLED = bool(disabled)
    return ai_runtime_status()


def ai_runtime_status() -> dict:
    """Inspect active kill-switch, template digest, and local model configuration."""
    env_disabled = os.getenv("CLASHBOLT_AI_DISABLED", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    model = os.getenv("CLASHBOLT_LOCAL_MODEL", "").strip()
    digest = os.getenv("CLASHBOLT_LOCAL_MODEL_DIGEST", "").strip()
    return {
        "ai_enabled_by_default": False,
        "kill_switch_active": env_disabled or _AI_RUNTIME_DISABLED,
        "env_disabled": env_disabled,
        "runtime_disabled": _AI_RUNTIME_DISABLED,
        "configured_model": model or None,
        "model_digest_pinned": bool(DIGEST_PATTERN.fullmatch(digest)),
        "prompt_template_version": PROMPT_TEMPLATE["version"],
        "prompt_template_sha256": PROMPT_TEMPLATE_SHA256,
        "max_context_tokens": MAX_CONTEXT_TOKENS,
        "max_output_tokens": MAX_OUTPUT_TOKENS,
    }


def _scrub_string(value: str) -> str:
    cleaned = value
    for pat in SECRET_PATTERNS:
        cleaned = pat.sub("[REDACTED]", cleaned)
    return cleaned


def _scrub_value(value: object) -> object:
    if isinstance(value, str):
        return _scrub_string(value)
    if isinstance(value, list):
        return [_scrub_value(item) for item in value]
    if isinstance(value, dict):
        return {k: _scrub_value(v) for k, v in value.items()}
    return value


def redact_outbound_payload(
    raw_data: dict, *, allowed_keys: tuple[str, ...] | list[str] | None = None
) -> dict:
    """Enforce strict key allowlist and secret scrubbing before sending data locally."""
    allowset = set(allowed_keys or PROMPT_TEMPLATE["allowed_data_keys"])
    filtered: dict[str, object] = {}
    for key in sorted(allowset):
        if key in raw_data:
            filtered[key] = _scrub_value(raw_data[key])
    return filtered


def estimate_tokens(text: str) -> int:
    """Deterministic conservative ~4-chars-per-token estimator."""
    return max(1, (len(text) + 3) // 4) if text else 0


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schedule: Literal["overlap", "serial"]
    conflict_edge: Literal["shared.inventory"]
    reason: str = Field(min_length=8, max_length=240)
    information_gain: float = Field(ge=0, le=1)


def _fallback_plan(
    baseline: dict,
    *,
    status: str,
    model: str | None = None,
    context_manifest: dict | None = None,
    telemetry: dict | None = None,
    model_digest: str | None = None,
) -> dict:
    manifest = context_manifest or {
        "prompt_template_id": PROMPT_TEMPLATE["template_id"],
        "prompt_template_version": PROMPT_TEMPLATE["version"],
        "prompt_template_sha256": PROMPT_TEMPLATE_SHA256,
        "estimated_tokens": 0,
        "max_context_tokens": MAX_CONTEXT_TOKENS,
        "truncated": False,
    }
    return {
        **baseline,
        "planner_kind": "DETERMINISTIC_FALLBACK",
        "model_status": status,
        "context_manifest": manifest,
        "attribution": {
            "model_id": model or None,
            "model_digest": model_digest,
            "prompt_template_version": PROMPT_TEMPLATE["version"],
            "prompt_template_sha256": PROMPT_TEMPLATE_SHA256,
        },
        "telemetry": telemetry
        or {
            "estimated_tokens": manifest["estimated_tokens"],
            "model_tokens_used": 0,
            "estimated_cost_usd": None,
            "latency_ms": 0.0,
            "prompt_logged": False,
        },
    }


def _validate_body_and_build(
    baseline: dict,
    *,
    model: str,
    body: object,
    expected_digest: str | None,
    context_manifest: dict,
    latency_ms: float,
) -> dict:
    if not isinstance(body, dict) or not isinstance(body.get("response"), str):
        raise ValueError("Local model response is missing a JSON string")
    if expected_digest is not None:
        reported = body.get("model_digest")
        if reported is not None and reported != expected_digest:
            return _fallback_plan(
                baseline,
                status="MODEL_DIGEST_MISMATCH",
                model=model,
                context_manifest=context_manifest,
                model_digest=expected_digest,
            )
    if len(body["response"]) > 4096:
        raise ValueError("Local model output exceeds the fixed size limit")
    token_count = body.get("eval_count", 0)
    if type(token_count) is not int or not 0 <= token_count <= MAX_OUTPUT_TOKENS:
        raise ValueError("Model output token usage exceeded budget")
    suggestion = Candidate.model_validate_json(body["response"])
    return {
        **baseline,
        "strategy": "model",
        "schedule": suggestion.schedule,
        "conflict_edge": suggestion.conflict_edge,
        "reason": suggestion.reason,
        "expected_information_gain": suggestion.information_gain,
        "planner_kind": "LOCAL_MODEL_UNPROMOTED",
        "model_id": model,
        "model_digest": expected_digest,
        "model_digest_pinned": expected_digest is not None,
        "model_policy_sha256": hashlib.sha256(PROMPT_VERSION.encode()).hexdigest(),
        "prompt_template_sha256": PROMPT_TEMPLATE_SHA256,
        "model_tokens_used": token_count,
        "model_token_budget": MAX_OUTPUT_TOKENS,
        "model_status": "VALIDATED_PROPOSAL",
        "context_manifest": context_manifest,
        "attribution": {
            "model_id": model,
            "model_digest": expected_digest,
            "prompt_template_version": PROMPT_TEMPLATE["version"],
            "prompt_template_sha256": PROMPT_TEMPLATE_SHA256,
        },
        "telemetry": {
            "estimated_tokens": context_manifest["estimated_tokens"],
            "model_tokens_used": token_count,
            "estimated_cost_usd": None,
            "latency_ms": round(latency_ms, 3),
            "prompt_logged": False,
        },
    }


def check_evaluation_freshness(
    recorded_template_sha256: str,
    recorded_model_digest: str | None = None,
    *,
    current_model_digest: str | None = None,
) -> dict:
    """Detect template or model-digest drift and mark prior evaluations stale."""
    reasons: list[str] = []
    if recorded_template_sha256 != PROMPT_TEMPLATE_SHA256:
        reasons.append("PROMPT_TEMPLATE_CHANGED")
    active_digest = (
        current_model_digest or os.getenv("CLASHBOLT_LOCAL_MODEL_DIGEST", "").strip() or None
    )
    if recorded_model_digest and active_digest and recorded_model_digest != active_digest:
        reasons.append("MODEL_DIGEST_CHANGED")
    return {
        "evaluation_stale": bool(reasons),
        "reasons": reasons,
        "current_template_sha256": PROMPT_TEMPLATE_SHA256,
        "current_model_digest": active_digest,
    }


def replay_model_plan(recorded_bundle: dict) -> dict:
    """Deterministically replay a recorded model response offline without HTTP."""
    variant = recorded_bundle.get("variant", "racy")
    if variant not in ("racy", "locked"):
        raise ValueError("Unsupported fixture variant for model replay")
    baseline = choose_plan(strategy="semantic", variant=variant)
    freshness = check_evaluation_freshness(
        str(recorded_bundle.get("prompt_template_sha256", "")),
        recorded_bundle.get("model_digest"),
        current_model_digest=recorded_bundle.get("model_digest"),
    )
    if freshness["evaluation_stale"]:
        return {
            **_fallback_plan(baseline, status="STALE_TEMPLATE_OR_MODEL"),
            "replay_status": "INVALIDATED",
            "evaluation_stale": True,
        }
    manifest = recorded_bundle.get("context_manifest") or {
        "prompt_template_id": PROMPT_TEMPLATE["template_id"],
        "prompt_template_version": PROMPT_TEMPLATE["version"],
        "prompt_template_sha256": PROMPT_TEMPLATE_SHA256,
        "estimated_tokens": 0,
        "max_context_tokens": MAX_CONTEXT_TOKENS,
        "truncated": False,
    }
    try:
        replayed = _validate_body_and_build(
            baseline,
            model=str(recorded_bundle.get("model_id", "recorded-local-model")),
            body=recorded_bundle.get("recorded_body"),
            expected_digest=recorded_bundle.get("model_digest"),
            context_manifest=manifest,
            latency_ms=0.0,
        )
    except (ValueError, KeyError, TypeError, ValidationError):
        return {
            **_fallback_plan(baseline, status="REPLAY_INVALID"),
            "replay_status": "INVALID",
        }
    return {**replayed, "replay_status": "REPRODUCED", "offline_replay": True}


async def propose_model_plan(
    variant: Literal["racy", "locked"],
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    extra_context: dict | None = None,
) -> dict:
    """One bounded local request; fail closed to a labeled baseline on errors."""
    baseline = choose_plan(strategy="semantic", variant=variant)
    if is_ai_disabled():
        return _fallback_plan(baseline, status="AI_KILL_SWITCH_DISABLED")

    model = os.getenv("CLASHBOLT_LOCAL_MODEL", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,80}", model):
        return _fallback_plan(baseline, status="NOT_CONFIGURED")

    raw_digest = os.getenv("CLASHBOLT_LOCAL_MODEL_DIGEST", "").strip()
    expected_digest: str | None = None
    if raw_digest:
        if not DIGEST_PATTERN.fullmatch(raw_digest):
            return _fallback_plan(baseline, status="MODEL_DIGEST_MISMATCH", model=model)
        expected_digest = raw_digest

    candidate_data = {
        "contract": PROMPT_TEMPLATE["version"],
        "target_id": TARGET_ID,
        "target_revision": TARGET_REVISION,
        "oracle_sha256": ORACLE_HASH,
        "fixture_variant": variant,
        "possible_schedules": ["overlap", "serial"],
        "known_operations": ["a.read", "b.read", "a.commit", "b.commit"],
    }
    if extra_context:
        candidate_data.update(extra_context)
    redacted_data = redact_outbound_payload(candidate_data)
    prompt_data_json = json.dumps(redacted_data, sort_keys=True)
    system_instructions = PROMPT_TEMPLATE["system_instructions"]
    estimated = estimate_tokens(system_instructions) + estimate_tokens(prompt_data_json)
    truncated = estimated > MAX_CONTEXT_TOKENS
    context_manifest = {
        "prompt_template_id": PROMPT_TEMPLATE["template_id"],
        "prompt_template_version": PROMPT_TEMPLATE["version"],
        "prompt_template_sha256": PROMPT_TEMPLATE_SHA256,
        "estimated_tokens": estimated,
        "max_context_tokens": MAX_CONTEXT_TOKENS,
        "truncated": truncated,
    }
    if truncated:
        return _fallback_plan(
            baseline,
            status="CONTEXT_TRUNCATED_ABSTAIN",
            model=model,
            context_manifest=context_manifest,
            model_digest=expected_digest,
        )

    payload = {
        "model": model,
        "system": system_instructions,
        "prompt": prompt_data_json,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0, "num_predict": MAX_OUTPUT_TOKENS},
    }
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(
            timeout=10, trust_env=False, follow_redirects=False, transport=transport
        ) as client:
            response = await client.post(MODEL_URL, json=payload)
            response.raise_for_status()
            body = response.json()
        latency_ms = (time.perf_counter() - t0) * 1000.0
        return _validate_body_and_build(
            baseline,
            model=model,
            body=body,
            expected_digest=expected_digest,
            context_manifest=context_manifest,
            latency_ms=latency_ms,
        )
    except (httpx.HTTPError, ValueError, KeyError, TypeError, ValidationError):
        latency_ms = (time.perf_counter() - t0) * 1000.0
        return _fallback_plan(
            baseline,
            status="UNAVAILABLE_OR_INVALID",
            model=model,
            context_manifest=context_manifest,
            model_digest=expected_digest,
            telemetry={
                "estimated_tokens": estimated,
                "model_tokens_used": 0,
                "estimated_cost_usd": None,
                "latency_ms": round(latency_ms, 3),
                "prompt_logged": False,
            },
        )
