"""Gap 8: Agent trajectory evaluation framework.

Measures trajectory quality alongside outcome quality for the model planner.
This builds the infrastructure for trajectory evaluation without claiming
held-out evidence or production certification.

Trajectory metrics:
- Step efficiency: actual steps vs. budget (lower ratio = more efficient)
- Schedule selection accuracy: did the planner choose a schedule that
  exposes the race condition vs. a no-op schedule?
- Reasoning chain quality: plan complexity relative to outcome
"""


def evaluate_trajectory(
    plan: dict,
    witness: dict,
    step_budget: int,
) -> dict:
    """Evaluate the quality of a single agent trajectory.

    Args:
        plan: The plan chosen by the planner (must have 'variant', 'schedule').
        witness: The execution witness (must have 'verdict', 'steps', 'complete').
        step_budget: The maximum step budget for this run.

    Returns:
        Trajectory quality metrics for this single execution.
    """
    if not isinstance(plan, dict) or not isinstance(witness, dict):
        raise TypeError("plan and witness must be dicts")
    if not isinstance(step_budget, int) or step_budget < 1:
        raise ValueError("step_budget must be a positive integer")

    variant = plan.get("variant", "unknown")
    schedule = plan.get("schedule", "unknown")
    verdict = witness.get("verdict", "UNKNOWN")
    steps_used = witness.get("steps", 0)
    complete = witness.get("complete", False)

    # Step efficiency: ratio of steps used to budget (1.0 = used full budget).
    step_efficiency = steps_used / step_budget if step_budget > 0 else 0.0

    # Schedule selection: for 'racy' variant, 'overlap' schedule is the
    # only one that can expose the race condition. 'serial' on 'racy' is
    # a wasted trial.
    if variant == "racy":
        schedule_optimal = schedule == "overlap"
    elif variant == "locked":
        # Both schedules are valid for locked — no race to find.
        schedule_optimal = True
    else:
        schedule_optimal = False

    # Verdict quality: FAIL on racy=controlled failure found (good),
    # PASS on locked=correct behavior confirmed (good).
    expected_outcome = (
        (variant == "racy" and verdict == "FAIL")
        or (variant == "locked" and verdict == "PASS")
    )

    return {
        "variant": variant,
        "schedule": schedule,
        "verdict": verdict,
        "complete": complete,
        "steps_used": steps_used,
        "step_budget": step_budget,
        "step_efficiency": round(step_efficiency, 4),
        "schedule_optimal": schedule_optimal,
        "expected_outcome": expected_outcome,
        "trajectory_score": _trajectory_score(
            step_efficiency, schedule_optimal, expected_outcome, complete,
        ),
    }


def _trajectory_score(
    step_efficiency: float,
    schedule_optimal: bool,
    expected_outcome: bool,
    complete: bool,
) -> float:
    """Composite trajectory quality score (0.0–1.0).

    Weights:
    - 40% outcome correctness (expected_outcome)
    - 30% schedule selection (schedule_optimal)
    - 20% completion (complete)
    - 10% step efficiency (inverse: fewer steps = better)
    """
    score = 0.0
    if expected_outcome:
        score += 0.40
    if schedule_optimal:
        score += 0.30
    if complete:
        score += 0.20
    # Efficiency bonus: using fewer steps is better.
    if step_efficiency > 0:
        score += 0.10 * max(0.0, 1.0 - step_efficiency)
    return round(score, 4)


def aggregate_trajectory_stats(trajectories: list[dict]) -> dict:
    """Aggregate trajectory metrics across multiple runs.

    Args:
        trajectories: List of trajectory dicts from evaluate_trajectory().

    Returns:
        Summary statistics across all trajectories.
    """
    if not trajectories:
        return {
            "count": 0,
            "mean_trajectory_score": 0.0,
            "mean_step_efficiency": 0.0,
            "schedule_optimal_rate": 0.0,
            "expected_outcome_rate": 0.0,
            "completion_rate": 0.0,
        }
    count = len(trajectories)
    return {
        "count": count,
        "mean_trajectory_score": round(
            sum(t["trajectory_score"] for t in trajectories) / count, 4,
        ),
        "mean_step_efficiency": round(
            sum(t["step_efficiency"] for t in trajectories) / count, 4,
        ),
        "schedule_optimal_rate": round(
            sum(1 for t in trajectories if t["schedule_optimal"]) / count, 4,
        ),
        "expected_outcome_rate": round(
            sum(1 for t in trajectories if t["expected_outcome"]) / count, 4,
        ),
        "completion_rate": round(
            sum(1 for t in trajectories if t["complete"]) / count, 4,
        ),
        "promotion_eligible": False,
        "promotion_reason": (
            "Trajectory statistics are descriptive only; "
            "no held-out evidence or independent reproduction"
        ),
    }
