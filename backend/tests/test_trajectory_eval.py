"""Tests for the trajectory evaluation module (Gap 8)."""

import pytest
from clashbolt.trajectory_eval import (
    aggregate_trajectory_stats,
    evaluate_trajectory,
)


class TestEvaluateTrajectory:
    def test_racy_overlap_fail(self):
        """Optimal trajectory: racy variant, overlap schedule, FAIL verdict."""
        result = evaluate_trajectory(
            plan={"variant": "racy", "schedule": "overlap"},
            witness={"verdict": "FAIL", "steps": 2, "complete": True},
            step_budget=4,
        )
        assert result["variant"] == "racy"
        assert result["schedule_optimal"] is True
        assert result["expected_outcome"] is True
        assert result["step_efficiency"] == 0.5
        assert result["trajectory_score"] > 0.8

    def test_racy_serial_wasted(self):
        """Suboptimal: serial schedule on racy wastes the trial."""
        result = evaluate_trajectory(
            plan={"variant": "racy", "schedule": "serial"},
            witness={"verdict": "PASS", "steps": 4, "complete": True},
            step_budget=4,
        )
        assert result["schedule_optimal"] is False
        assert result["expected_outcome"] is False
        assert result["trajectory_score"] < 0.5

    def test_locked_pass(self):
        """Locked variant PASS is the expected outcome."""
        result = evaluate_trajectory(
            plan={"variant": "locked", "schedule": "overlap"},
            witness={"verdict": "PASS", "steps": 3, "complete": True},
            step_budget=4,
        )
        assert result["expected_outcome"] is True
        assert result["schedule_optimal"] is True

    def test_incomplete_execution(self):
        """Incomplete execution reduces trajectory score."""
        result = evaluate_trajectory(
            plan={"variant": "racy", "schedule": "overlap"},
            witness={"verdict": "UNKNOWN", "steps": 0, "complete": False},
            step_budget=4,
        )
        assert result["complete"] is False
        assert result["trajectory_score"] < 0.5

    def test_bad_inputs(self):
        with pytest.raises(TypeError):
            evaluate_trajectory("not a dict", {}, 4)
        with pytest.raises(ValueError):
            evaluate_trajectory({}, {}, 0)


class TestAggregateTrajectoryStats:
    def test_empty(self):
        result = aggregate_trajectory_stats([])
        assert result["count"] == 0
        assert result["mean_trajectory_score"] == 0.0

    def test_single(self):
        traj = evaluate_trajectory(
            plan={"variant": "racy", "schedule": "overlap"},
            witness={"verdict": "FAIL", "steps": 2, "complete": True},
            step_budget=4,
        )
        result = aggregate_trajectory_stats([traj])
        assert result["count"] == 1
        assert result["mean_trajectory_score"] == traj["trajectory_score"]
        assert result["schedule_optimal_rate"] == 1.0
        assert result["expected_outcome_rate"] == 1.0
        assert result["completion_rate"] == 1.0
        assert result["promotion_eligible"] is False

    def test_mixed(self):
        good = evaluate_trajectory(
            plan={"variant": "racy", "schedule": "overlap"},
            witness={"verdict": "FAIL", "steps": 2, "complete": True},
            step_budget=4,
        )
        bad = evaluate_trajectory(
            plan={"variant": "racy", "schedule": "serial"},
            witness={"verdict": "PASS", "steps": 4, "complete": True},
            step_budget=4,
        )
        result = aggregate_trajectory_stats([good, bad])
        assert result["count"] == 2
        assert 0.0 < result["mean_trajectory_score"] < 1.0
        assert result["schedule_optimal_rate"] == 0.5
