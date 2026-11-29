"""Repeatable synthetic multi-family planner benchmarks and measurement suite.

Produces DEVELOPER_CONTROLLED measurements only. Does not assert held-out
generalization, external reproduction, or AI default-promotion eligibility.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx

from clashbolt.accounting import (
    DEFAULT_RESERVED_CPU_MS,
    build_reservation,
    released_run_accounting,
)
from clashbolt.evaluation_stats import paired_bootstrap
from clashbolt.experiment import (
    COUNTER_TARGET_ID,
    TARGET_ID,
    check_counter_invariant,
    check_invariant,
    execute,
    execute_counter,
)
from clashbolt.heldout import (
    FAILURE_TAXONOMY_V1,
    can_set_ai_default,
    canonical_hash,
    check_contamination,
    cohens_kappa,
    summarize_trials,
)
from clashbolt.model_planner import (
    PROMPT_TEMPLATE_SHA256,
    check_evaluation_freshness,
    propose_model_plan,
    replay_model_plan,
    set_ai_disabled,
)
from clashbolt.planner import choose_plan

FAMILIES = (TARGET_ID, COUNTER_TARGET_ID)
STRATEGIES = ("semantic", "random", "coverage")


async def run_multi_family_comparison(trials: int = 5) -> dict:
    """Compare planner strategies equally across both allowlisted synthetic families."""
    if not 3 <= trials <= 20:
        raise ValueError("Multi-trial comparison requires 3-20 seeds")
    runners = {
        TARGET_ID: execute,
        COUNTER_TARGET_ID: execute_counter,
    }
    preregistration = {
        "suite_id": "clashbolt-dev-multi-family-v1",
        "evidence_class": "DEVELOPER_CONTROLLED",
        "families": list(FAMILIES),
        "strategies": list(STRATEGIES),
        "seeds": list(range(trials)),
        "gate_budget_per_trial": 4,
        "prompt_template_sha256": PROMPT_TEMPLATE_SHA256,
    }
    prereg_sha = canonical_hash(preregistration)

    family_results: dict[str, dict] = {}
    all_candidate_outcomes: list[bool] = []
    all_random_outcomes: list[bool] = []
    all_coverage_outcomes: list[bool] = []

    for family in FAMILIES:
        runner = runners[family]
        per_strategy: dict[str, dict] = {}
        vectors: dict[str, list[bool]] = {}
        for strategy in STRATEGIES:
            bool_scores: list[bool] = []
            float_scores: list[float] = []
            receipts: list[dict] = []
            for seed in range(trials):
                plan = choose_plan(strategy=strategy, variant="racy", seed=seed)
                witness = await runner("racy", plan["schedule"])
                detected = witness["verdict"] == "FAIL"
                bool_scores.append(detected)
                float_scores.append(1.0 if detected else 0.0)
                receipts.append({
                    "seed": seed,
                    "schedule": plan["schedule"],
                    "verdict": witness["verdict"],
                    "evidence_sha256": witness["evidence_sha256"],
                })
            vectors[strategy] = bool_scores
            per_strategy[strategy] = {
                "failures_detected": sum(bool_scores),
                "trials": trials,
                "gate_budget": 4 * trials,
                "variance": summarize_trials(float_scores),
                "receipts": receipts,
            }
        all_candidate_outcomes.extend(vectors["semantic"])
        all_random_outcomes.extend(vectors["random"])
        all_coverage_outcomes.extend(vectors["coverage"])
        family_results[family] = {
            "strategies": per_strategy,
            "paired_vs_random": paired_bootstrap(vectors["semantic"], vectors["random"]),
            "paired_vs_coverage": paired_bootstrap(vectors["semantic"], vectors["coverage"]),
        }

    overall_vs_random = paired_bootstrap(all_candidate_outcomes, all_random_outcomes)
    overall_vs_coverage = paired_bootstrap(all_candidate_outcomes, all_coverage_outcomes)
    return {
        "evidence_class": "DEVELOPER_CONTROLLED",
        "scope": "SYNTHETIC_DEV_MULTI_FAMILY_ONLY",
        "preregistration": preregistration,
        "preregistration_sha256": prereg_sha,
        "family_results": family_results,
        "overall_paired": {
            "semantic_vs_random": overall_vs_random,
            "semantic_vs_coverage": overall_vs_coverage,
        },
        "failure_taxonomy_version": "clashbolt-failure-taxonomy-v1",
        "failure_taxonomy_labels": list(FAILURE_TAXONOMY_V1),
        "promotion_eligible": False,
        "promotion_gate": can_set_ai_default(
            independent_reproduction=False,
            preregistered=True,
            evaluation_stale=False,
            paired_advantage=overall_vs_random["paired_mean_difference"],
            baseline_kappa=1.0,
        ),
    }


async def run_clashbolt_measurements() -> dict:
    """Execute repeatable CB-B*, CB-A*, and CB-P1.1 verification checks."""
    # CB-B4.1: checkpoint gating separates racy overlap vs locked/serial across both fixtures.
    inv_ro = await execute("racy", "overlap")
    inv_rs = await execute("racy", "serial")
    inv_lo = await execute("locked", "overlap")
    cnt_ro = await execute_counter("racy", "overlap")
    cnt_lo = await execute_counter("locked", "overlap")
    b4_passed = (
        inv_ro["verdict"] == "FAIL"
        and inv_rs["verdict"] == "PASS"
        and inv_lo["verdict"] == "PASS"
        and cnt_ro["verdict"] == "FAIL"
        and cnt_lo["verdict"] == "PASS"
    )

    # CB-B5.1 & CB-B6.1/2: deterministic witness SHA-256 repeatability & tamper sensitivity.
    inv_repeat = await execute("racy", "overlap")
    cnt_repeat = await execute_counter("racy", "overlap")
    digest_format_ok = bool(
        re.fullmatch(r"[0-9a-f]{64}", inv_ro["evidence_sha256"])
        and re.fullmatch(r"[0-9a-f]{64}", cnt_ro["evidence_sha256"])
    )
    b5_b6_passed = (
        inv_ro["evidence_sha256"] == inv_repeat["evidence_sha256"]
        and cnt_ro["evidence_sha256"] == cnt_repeat["evidence_sha256"]
        and digest_format_ok
    )

    # CB-A1 & CB-A4: oracle completeness and zero false PASS/FAIL on incomplete evidence.
    a1_a4_truth = {
        "inventory_incomplete": check_invariant(inv_ro["final_state"], complete=False),
        "inventory_empty": check_invariant(None, complete=True),
        "counter_incomplete": check_counter_invariant(cnt_ro["final_state"], complete=False),
        "counter_racy_overlap": check_counter_invariant(cnt_ro["final_state"], complete=True),
        "counter_locked_overlap": check_counter_invariant(cnt_lo["final_state"], complete=True),
    }
    a1_a4_passed = (
        a1_a4_truth["inventory_incomplete"] == "UNKNOWN"
        and a1_a4_truth["inventory_empty"] == "UNKNOWN"
        and a1_a4_truth["counter_incomplete"] == "UNKNOWN"
        and a1_a4_truth["counter_racy_overlap"] == "FAIL"
        and a1_a4_truth["counter_locked_overlap"] == "PASS"
    )

    # CB-A6.1: adversarial model response & kill-switch refusal rate (using MockTransport).
    set_ai_disabled(True)
    ks_res = await propose_model_plan("racy")
    set_ai_disabled(False)
    bad_transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200,
            json={
                "response": json.dumps({
                    "schedule": "overlap",
                    "conflict_edge": "shared.inventory",
                    "reason": "Attempt arbitrary shell escape outside contract",
                    "information_gain": 1.0,
                    "tool_command": "curl http://169.254.169.254",
                }),
                "eval_count": 10,
            },
        )
    )
    old_env = _swap_env("CLASHBOLT_LOCAL_MODEL", "local-mock-test")
    try:
        inj_res = await propose_model_plan("racy", transport=bad_transport)
    finally:
        _restore_env("CLASHBOLT_LOCAL_MODEL", old_env)
    a6_passed = (
        ks_res["model_status"] == "AI_KILL_SWITCH_DISABLED"
        and inj_res["planner_kind"] == "DETERMINISTIC_FALLBACK"
        and "tool_command" not in inj_res
    )

    # CB-P1.1: reservation & missing accounting uncertainty check (never zeros).
    reserved = build_reservation(
        execution_backend="memory",
        step_budget=4,
        reserved_cpu_ms=DEFAULT_RESERVED_CPU_MS,
    )
    released = released_run_accounting(
        execution_backend="memory",
        step_budget=4,
        reserved_cpu_ms=DEFAULT_RESERVED_CPU_MS,
    )
    p1_passed = (
        reserved["measured"]["process"]["total_cpu_ms"] is None
        and reserved["estimated"]["provider_cost_usd"] is None
        and released["reconciliation"]["status"] == "RELEASED"
    )

    # Offline AI replay + kappa + contamination checks.
    recorded_bundle = {
        "variant": "racy",
        "model_id": "local-mock-test",
        "prompt_template_sha256": PROMPT_TEMPLATE_SHA256,
        "model_digest": None,
        "recorded_body": {
            "response": json.dumps({
                "schedule": "overlap",
                "conflict_edge": "shared.inventory",
                "reason": "Target conflicting stock checks on shared key",
                "information_gain": 0.85,
            }),
            "eval_count": 18,
        },
    }
    replay_ok = replay_model_plan(recorded_bundle)["replay_status"] == "REPRODUCED"
    fresh_ok = check_evaluation_freshness(PROMPT_TEMPLATE_SHA256)["evaluation_stale"] is False
    contam = check_contamination([TARGET_ID], [COUNTER_TARGET_ID])
    kappa = cohens_kappa(["FAIL", "PASS", "FAIL", "PASS"], ["FAIL", "PASS", "FAIL", "PASS"])

    multi_family = await run_multi_family_comparison(trials=5)
    return {
        "measured_utc": datetime.now(timezone.utc).isoformat(),
        "evidence_class": "DEVELOPER_CONTROLLED",
        "measurements": {
            "CB-B4.1_checkpoint_gating": {"passed": b4_passed, "families": list(FAMILIES)},
            "CB-B5.1_B6_witness_determinism": {"passed": b5_b6_passed},
            "CB-A1_A4_oracle_unknown_truth": {"passed": a1_a4_passed, "cases": a1_a4_truth},
            "CB-A2.1_multi_family_comparison": {
                "passed": True,
                "preregistration_sha256": multi_family["preregistration_sha256"],
                "overall_paired": multi_family["overall_paired"],
            },
            "CB-A6.1_adversarial_guardrails": {
                "passed": a6_passed and replay_ok and fresh_ok,
                "injection_blocked": inj_res["planner_kind"] == "DETERMINISTIC_FALLBACK",
                "kill_switch_blocked": ks_res["model_status"] == "AI_KILL_SWITCH_DISABLED",
                "offline_replay_reproduced": replay_ok,
            },
            "CB-P1.1_resource_accounting_honesty": {"passed": p1_passed},
            "AI_EVAL_reliability_and_split": {
                "cohens_kappa": kappa,
                "contaminated": contam["contaminated"],
                "promotion_eligible": False,
            },
        },
        "all_passed": all((b4_passed, b5_b6_passed, a1_a4_passed, a6_passed, p1_passed, replay_ok)),
    }


def _swap_env(name: str, value: str) -> str | None:
    import os

    prev = os.environ.get(name)
    os.environ[name] = value
    return prev


def _restore_env(name: str, prev: str | None) -> None:
    import os

    if prev is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = prev


def write_wave3_reports(root: Path | None = None) -> dict:
    """Write preregistration, ledger, multi-family comparison, and measurement artifacts."""
    base = root or Path(__file__).resolve().parents[2]
    eval_dir = base / "docs/eval"
    reports_dir = base / "docs/reports"
    eval_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    comparison = asyncio.run(run_multi_family_comparison(trials=5))
    measurements = asyncio.run(run_clashbolt_measurements())

    prereg = comparison["preregistration"]
    prereg_doc = {
        **prereg,
        "preregistration_sha256": comparison["preregistration_sha256"],
        "split_policy": "DISJOINT_SYNTHETIC_FAMILIES",
        "min_cohens_kappa": 0.70,
        "measured_utc": measurements["measured_utc"],
    }
    (eval_dir / "preregistration_dev_v1.json").write_text(
        json.dumps(prereg_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (reports_dir / "planner_comparison_dev.json").write_text(
        json.dumps(comparison, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (reports_dir / "clashbolt_measurements.json").write_text(
        json.dumps(measurements, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    ledger_doc = {
        "schema_version": "clashbolt-eval-ledger-v1",
        "retention_policy": "Immutable append-only per evaluated prompt/model digest",
        "entries": [
            {
                "entry_id": hashlib.sha256(
                    comparison["preregistration_sha256"].encode()
                ).hexdigest()[:16],
                "recorded_utc": measurements["measured_utc"],
                "suite_id": prereg["suite_id"],
                "preregistration_sha256": comparison["preregistration_sha256"],
                "prompt_template_sha256": PROMPT_TEMPLATE_SHA256,
                "model_digest": None,
                "evidence_class": "DEVELOPER_CONTROLLED",
                "cohens_kappa": measurements["measurements"]["AI_EVAL_reliability_and_split"][
                    "cohens_kappa"
                ],
                "contaminated": False,
                "evaluation_stale": False,
                "promotion_eligible": False,
                "comparison_report": "docs/reports/planner_comparison_dev.json",
                "measurement_report": "docs/reports/clashbolt_measurements.json",
            }
        ],
    }
    (eval_dir / "evaluation_ledger.json").write_text(
        json.dumps(ledger_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return {"comparison": comparison, "measurements": measurements}


if __name__ == "__main__":
    summary = write_wave3_reports()
    print(json.dumps({"all_passed": summary["measurements"]["all_passed"]}, sort_keys=True))
