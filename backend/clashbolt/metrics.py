"""Minimal local-only Prometheus exposition with no secrets or dependencies."""

import threading
from collections import OrderedDict

RUN_STATES = ("PENDING", "RUNNING", "CANCELLING", "CANCELLED", "COMPLETE", "UNKNOWN")
VERIFY_STATES = ("PENDING", "RUNNING", "COMPLETE", "UNKNOWN")

# In-process request duration tracking — no external dependencies.
_LOCK = threading.Lock()
_REQUEST_DURATIONS: OrderedDict[tuple[str, str, str], list[float]] = OrderedDict()
_MAX_SAMPLES = 1000
_MAX_ROUTE_KEYS = 256  # Prevent cardinality explosion from arbitrary paths.

# Gap 5: Database connection health tracking.
_DB_LOCK = threading.Lock()
_DB_ACQUIRE_SAMPLES: list[float] = []
_DB_ACQUIRE_MAX = 500
_DB_ERRORS: int = 0

# Gap 3: Rate limiting rejection counter.
_RL_LOCK = threading.Lock()
_RL_REJECTIONS: int = 0


def record_request_duration(method: str, path: str, status_code: int, duration_ms: float) -> None:
    """Record a request duration sample for Prometheus exposition."""
    # Normalize path to route pattern to avoid cardinality explosion.
    route = _normalize_route(path)
    key = (method, route, str(status_code))
    with _LOCK:
        samples = _REQUEST_DURATIONS.setdefault(key, [])
        samples.append(duration_ms)
        if len(samples) > _MAX_SAMPLES:
            # Keep the most recent samples.
            _REQUEST_DURATIONS[key] = samples[-_MAX_SAMPLES:]
        _REQUEST_DURATIONS.move_to_end(key)
        # Cap total route keys to prevent memory growth from arbitrary paths.
        while len(_REQUEST_DURATIONS) > _MAX_ROUTE_KEYS:
            _REQUEST_DURATIONS.popitem(last=False)


def _normalize_route(path: str) -> str:
    """Replace UUID path segments with :id and unrecognized segments with :param.

    Known static segments are preserved verbatim; anything else is collapsed
    to prevent label cardinality explosion from arbitrary request paths.
    """
    _STATIC_SEGMENTS = frozenset({
        "api", "runs", "experiments", "oracle", "proposals", "agent",
        "plans", "tools", "tool-capabilities", "auth", "health",
        "ready", "catalog", "release-profile", "operations", "metrics",
        "traces", "dead-letters", "context", "quality", "feedback",
        "frontier", "approve", "revoke", "replay", "stream", "reviews",
        "exports", "reduction", "verification-jobs", "session", "run",
        "model", "evaluate", "reconcile", "ai-status", "ai-kill-switch",
        "model-budget", "tool-audit", "me", "projects", "select-project",
        "login", "logout", "trajectory-eval", "gaps", "history",
    })
    parts = path.strip("/").split("/")
    normalized = []
    for part in parts:
        # UUIDs are 32 hex chars with 4 dashes (36 total).
        if len(part) == 36 and part.count("-") == 4:
            normalized.append(":id")
        # Hex-ish strings >= 12 chars (hex run IDs, etc.)
        elif len(part) >= 12 and all(c in "0123456789abcdef-" for c in part.lower()):
            normalized.append(":id")
        elif part in _STATIC_SEGMENTS:
            normalized.append(part)
        else:
            # Unrecognized segment — collapse to prevent cardinality.
            normalized.append(":param")
    return "/" + "/".join(normalized)


def _escape_prom_label(value: str) -> str:
    """Escape backslash, double quote, and newline for Prometheus label values."""
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def request_duration_metrics() -> str:
    """Render request duration percentiles as Prometheus gauges."""
    with _LOCK:
        snapshot = {k: list(v) for k, v in _REQUEST_DURATIONS.items()}
    if not snapshot:
        return ""
    lines = [
        "# HELP clashbolt_request_duration_ms Request duration in milliseconds",
        "# TYPE clashbolt_request_duration_ms summary",
    ]
    for (method, route, status), samples in sorted(snapshot.items()):
        samples.sort()
        count = len(samples)
        total = sum(samples)
        labels = (
            f'method="{_escape_prom_label(method)}",'
            f'route="{_escape_prom_label(route)}",'
            f'status="{_escape_prom_label(status)}"'
        )
        quantiles = (
            ("0.5", count // 2),
            ("0.95", int(count * 0.95)),
            ("0.99", int(count * 0.99)),
        )
        for quantile, idx in quantiles:
            idx = min(idx, count - 1)
            value = samples[idx]
            lines.append(
                f'clashbolt_request_duration_ms'
                f'{{quantile="{quantile}",{labels}}} {value:.3f}'
            )
        lines.append(f"clashbolt_request_duration_ms_sum{{{labels}}} {total:.3f}")
        lines.append(f"clashbolt_request_duration_ms_count{{{labels}}} {count}")
    return "\n".join(lines) + "\n"


def record_db_connection_acquire(duration_ms: float, *, success: bool) -> None:
    """Record a database connection acquisition attempt."""
    with _DB_LOCK:
        global _DB_ERRORS
        _DB_ACQUIRE_SAMPLES.append(duration_ms)
        if len(_DB_ACQUIRE_SAMPLES) > _DB_ACQUIRE_MAX:
            _DB_ACQUIRE_SAMPLES[:] = _DB_ACQUIRE_SAMPLES[-_DB_ACQUIRE_MAX:]
        if not success:
            _DB_ERRORS += 1


def db_health_metrics() -> str:
    """Render database connection health as Prometheus gauges."""
    with _DB_LOCK:
        samples = list(_DB_ACQUIRE_SAMPLES)
        errors = _DB_ERRORS
    if not samples:
        return ""
    samples.sort()
    count = len(samples)
    p50 = samples[count // 2]
    p95 = samples[min(int(count * 0.95), count - 1)]
    p99 = samples[min(int(count * 0.99), count - 1)]
    lines = [
        "# HELP clashbolt_db_connection_acquire_ms DB connection acquire time in ms",
        "# TYPE clashbolt_db_connection_acquire_ms summary",
        f'clashbolt_db_connection_acquire_ms{{quantile="0.5"}} {p50:.3f}',
        f'clashbolt_db_connection_acquire_ms{{quantile="0.95"}} {p95:.3f}',
        f'clashbolt_db_connection_acquire_ms{{quantile="0.99"}} {p99:.3f}',
        f"clashbolt_db_connection_acquire_ms_count {count}",
        f"clashbolt_db_connection_acquire_ms_sum {sum(samples):.3f}",
        "# HELP clashbolt_db_connection_errors_total DB connection error count",
        "# TYPE clashbolt_db_connection_errors_total counter",
        f"clashbolt_db_connection_errors_total {errors}",
    ]
    return "\n".join(lines) + "\n"


def record_rate_limit_reject() -> None:
    """Increment the rate-limit rejection counter."""
    with _RL_LOCK:
        global _RL_REJECTIONS
        _RL_REJECTIONS += 1


def rate_limit_metrics() -> str:
    """Render rate-limiting rejections as a Prometheus counter."""
    with _RL_LOCK:
        rejections = _RL_REJECTIONS
    if rejections == 0:
        return ""
    lines = [
        "# HELP clashbolt_rate_limit_rejections_total Requests rejected by rate limiter",
        "# TYPE clashbolt_rate_limit_rejections_total counter",
        f"clashbolt_rate_limit_rejections_total {rejections}",
    ]
    return "\n".join(lines) + "\n"


def operational_metrics(snapshot: dict) -> str:
    """Never interpolate arbitrary DB labels into monitoring output."""
    lines = [
        "# HELP clashbolt_runs Control-plane runs by authoritative state",
        "# TYPE clashbolt_runs gauge",
    ]
    for state in RUN_STATES:
        lines.append(
            f'clashbolt_runs{{state="{state}"}} {int(snapshot["runs"].get(state, 0))}'
        )
    lines.extend((
        "# HELP clashbolt_verification_jobs Verification jobs by state",
        "# TYPE clashbolt_verification_jobs gauge",
    ))
    for state in VERIFY_STATES:
        lines.append(
            f'clashbolt_verification_jobs{{state="{state}"}} '
            f'{int(snapshot["verifications"].get(state, 0))}'
        )
    lines.extend((
        "# HELP clashbolt_quarantined_agent_plans Agent decisions quarantined as UNKNOWN",
        "# TYPE clashbolt_quarantined_agent_plans gauge",
        f'clashbolt_quarantined_agent_plans '
        f'{int(snapshot.get("quarantined_agent_plans", 0))}',
        "# HELP clashbolt_responsive_workers Recently responding worker processes",
        "# TYPE clashbolt_responsive_workers gauge",
        f'clashbolt_responsive_workers {int(snapshot["responsive_workers"])}',
        "# HELP clashbolt_worker_records Known workers in the last day",
        "# TYPE clashbolt_worker_records gauge",
        f'clashbolt_worker_records {len(snapshot["workers"])}',
        "# HELP clashbolt_native_slots_occupied Active native target claims",
        "# TYPE clashbolt_native_slots_occupied gauge",
        f'clashbolt_native_slots_occupied {int(snapshot.get("native_slots_occupied", 0))}',
        "# HELP clashbolt_native_slots_limit Configured active native target claim limit",
        "# TYPE clashbolt_native_slots_limit gauge",
        f'clashbolt_native_slots_limit {int(snapshot.get("native_slots_limit", 2))}',
        "# HELP clashbolt_oldest_pending_seconds Oldest pending run age in seconds",
        "# TYPE clashbolt_oldest_pending_seconds gauge",
        f'clashbolt_oldest_pending_seconds '
        f'{max(0.0, float(snapshot.get("oldest_pending_seconds", 0))):.3f}',
        "# HELP clashbolt_run_start_p95_seconds P95 first claim latency over 7 days",
        "# TYPE clashbolt_run_start_p95_seconds gauge",
        f'clashbolt_run_start_p95_seconds '
        f'{max(0.0, float(snapshot.get("start_p95_seconds", 0))):.3f}',
    ))
    resources = snapshot.get("resources")
    if isinstance(resources, dict):
        runs_7d = resources.get("runs_7d") or {}
        lines.extend((
            "# HELP clashbolt_open_reserved_cpu_ms Open experiment CPU reservation in ms",
            "# TYPE clashbolt_open_reserved_cpu_ms gauge",
            f'clashbolt_open_reserved_cpu_ms {int(resources.get("open_reserved_cpu_ms", 0))}',
            "# HELP clashbolt_max_reserved_cpu_ms Project CPU reservation limit in ms",
            "# TYPE clashbolt_max_reserved_cpu_ms gauge",
            f'clashbolt_max_reserved_cpu_ms {int(resources.get("max_reserved_cpu_ms", 0))}',
            "# HELP clashbolt_runs_overspent_7d Overspent runs in the last 7 days",
            "# TYPE clashbolt_runs_overspent_7d gauge",
            f'clashbolt_runs_overspent_7d {int(runs_7d.get("overspent_count", 0))}',
            "# HELP clashbolt_runs_accounting_uncertain_7d Uncertain accounting runs over 7 days",
            "# TYPE clashbolt_runs_accounting_uncertain_7d gauge",
            f'clashbolt_runs_accounting_uncertain_7d {int(runs_7d.get("uncertain_count", 0))}',
        ))
        for metric_name, field_name, help_text in (
            (
                "clashbolt_measured_worker_cpu_ms_7d",
                "measured_worker_cpu_ms_total",
                "Measured worker process CPU time in ms over 7 days",
            ),
            (
                "clashbolt_measured_app_wall_ms_7d",
                "measured_app_wall_ms_total",
                "Measured application execution wall time in ms over 7 days",
            ),
            (
                "clashbolt_measured_db_active_ms_7d",
                "measured_db_active_ms_total",
                "Measured disposable target PostgreSQL active time in ms over 7 days",
            ),
        ):
            value = runs_7d.get(field_name)
            if value is not None:
                lines.extend((
                    f"# HELP {metric_name} {help_text}",
                    f"# TYPE {metric_name} gauge",
                    f"{metric_name} {max(0.0, float(value)):.3f}",
                ))
    cancellation = snapshot.get("cancellation")
    if isinstance(cancellation, dict):
        lines.extend((
            "# HELP clashbolt_cancel_samples_7d Completed cancellation samples over 7 days",
            "# TYPE clashbolt_cancel_samples_7d gauge",
            f'clashbolt_cancel_samples_7d {int(cancellation.get("sample_count", 0))}',
            "# HELP clashbolt_cancel_in_flight In-flight cancellations awaiting reconciliation",
            "# TYPE clashbolt_cancel_in_flight gauge",
            f'clashbolt_cancel_in_flight {int(cancellation.get("in_flight", 0))}',
        ))
        p95 = cancellation.get("p95_seconds")
        if p95 is not None:
            lines.extend((
                "# HELP clashbolt_cancel_latency_p95_seconds P95 cancellation latency over 7 days",
                "# TYPE clashbolt_cancel_latency_p95_seconds gauge",
                f"clashbolt_cancel_latency_p95_seconds {max(0.0, float(p95)):.3f}",
            ))
    target_reset = snapshot.get("target_reset")
    if isinstance(target_reset, dict):
        lines.extend((
            "# HELP clashbolt_target_reset_samples_7d Cleaned disposable targets over 7 days",
            "# TYPE clashbolt_target_reset_samples_7d gauge",
            f'clashbolt_target_reset_samples_7d {int(target_reset.get("sample_count", 0))}',
            "# HELP clashbolt_target_reset_unknown_7d Target cleanups with unknown status over 7d",
            "# TYPE clashbolt_target_reset_unknown_7d gauge",
            f'clashbolt_target_reset_unknown_7d {int(target_reset.get("unknown_count", 0))}',
        ))
        reset_p95 = target_reset.get("reset_p95_ms")
        if reset_p95 is not None:
            lines.extend((
                "# HELP clashbolt_target_reset_p95_ms P95 disposable target provision+teardown ms",
                "# TYPE clashbolt_target_reset_p95_ms gauge",
                f"clashbolt_target_reset_p95_ms {max(0.0, float(reset_p95)):.3f}",
            ))
    return "\n".join(lines) + "\n"
