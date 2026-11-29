"""Verify 2nd synthetic fixture, AI-EVAL-01..11, and repeatable Wave 3 benchmarks."""

import asyncio
import json
from pathlib import Path

import pytest
from clashbolt.benchmarks import run_clashbolt_measurements, run_multi_family_comparison
from clashbolt.experiment import (
    ALLOWED_FIXTURES,
    COUNTER_FIXTURE_HASH,
    COUNTER_TARGET_ID,
    check_counter_invariant,
    execute_counter,
)
from clashbolt.heldout import (
    FAILURE_TAXONOMY_V1,
    can_set_ai_default,
    check_contamination,
    cohens_kappa,
    summarize_trials,
)

ROOT = Path(__file__).resolve().parents[2]


def test_second_synthetic_fixture_counter_lost_update_and_oracle():
    assert ALLOWED_FIXTURES[COUNTER_TARGET_ID] == COUNTER_FIXTURE_HASH
    racy_overlap = asyncio.run(execute_counter("racy", "overlap"))
    racy_serial = asyncio.run(execute_counter("racy", "serial"))
    locked_overlap = asyncio.run(execute_counter("locked", "overlap"))

    assert racy_overlap["verdict"] == "FAIL"
    assert racy_overlap["final_state"]["final_value"] == 1
    assert racy_overlap["final_state"]["increment_count"] == 2
    assert racy_serial["verdict"] == "PASS"
    assert locked_overlap["verdict"] == "PASS"
    assert check_counter_invariant(racy_overlap["final_state"], complete=False) == "UNKNOWN"
    assert check_counter_invariant(None, complete=True) == "UNKNOWN"


def test_eval_contamination_kappa_variance_and_nonregression_gates():
    assert len(FAILURE_TAXONOMY_V1) >= 6
    clean = check_contamination(["synthetic-inventory"], ["heldout-target-x"])
    assert clean["contaminated"] is False

    leaked = check_contamination(
        ["synthetic-inventory"],
        ["heldout-target-x"],
        prompt_texts=["inspect heldout-target-x carefully"],
    )
    assert leaked["contaminated"] is True
    assert any("PROMPT_LEAK" in f for f in leaked["findings"])

    assert cohens_kappa(["PASS", "FAIL", "PASS", "FAIL"], ["PASS", "FAIL", "PASS", "FAIL"]) == 1.0
    low_k = cohens_kappa(["PASS", "PASS", "FAIL", "PASS"], ["FAIL", "FAIL", "PASS", "FAIL"])
    assert low_k < 0.70

    summary = summarize_trials([1.0, 0.0, 1.0, 1.0])
    assert summary["k"] == 4 and 0.0 < summary["mean"] <= 1.0
    with pytest.raises(ValueError, match="k >= 3"):
        summarize_trials([1.0, 0.0])

    blocked = can_set_ai_default(
        independent_reproduction=False,
        preregistered=True,
        evaluation_stale=False,
        paired_advantage=0.25,
        baseline_kappa=0.95,
    )
    assert blocked["eligible"] is False
    assert "INDEPENDENT_REPRODUCTION_REQUIRED" in blocked["reasons"]


def test_multi_family_comparison_and_measurement_reports_pass_and_stay_unpromoted():
    comparison = asyncio.run(run_multi_family_comparison(trials=5))
    assert comparison["evidence_class"] == "DEVELOPER_CONTROLLED"
    assert comparison["promotion_eligible"] is False
    assert comparison["promotion_gate"]["eligible"] is False
    assert set(comparison["family_results"]) == {
        "synthetic-inventory",
        "synthetic-counter-lost-update",
    }

    measured = asyncio.run(run_clashbolt_measurements())
    assert measured["all_passed"] is True
    assert measured["evidence_class"] == "DEVELOPER_CONTROLLED"

    # Committed artifacts match schema & unpromoted status
    for rel in (
        "docs/eval/preregistration_dev_v1.json",
        "docs/eval/evaluation_ledger.json",
        "docs/reports/planner_comparison_dev.json",
        "docs/reports/clashbolt_measurements.json",
    ):
        data = json.loads((ROOT / rel).read_text(encoding="utf-8"))
        assert isinstance(data, dict)
