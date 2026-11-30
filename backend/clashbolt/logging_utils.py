"""Structured UTC JSON logging with strict secret and sensitive-evidence redaction."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

SENSITIVE_KEYS = frozenset({
    "password",
    "password_hash",
    "token",
    "operator_token",
    "reviewer_token",
    "session_secret",
    "secret",
    "authorization",
    "cookie",
    "dsn",
    "database_url",
    "target_admin_url",
    "witness",
    "observed_steps",
    "final_state",
    "evidence",
    "prompt",
})

_REDACT_PATTERNS = (
    (re.compile(r"postgres(?:ql)?://[^\s\"']+", re.IGNORECASE), "[REDACTED_DSN]"),
    (re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE), "Bearer [REDACTED]"),
    (
        re.compile(r"(password|secret|token|apikey|api_key)\s*=\s*[^\s,;\"']+", re.IGNORECASE),
        r"\1=[REDACTED]",
    ),
    (re.compile(r"\bAKIA[A-Z0-9]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"cb-canary-[A-Za-z0-9_-]+"), "[REDACTED_CANARY]"),
)


def redact_value(value: Any, *, key: str | None = None) -> Any:
    """Recursively strip sensitive keys and secret/canary tokens from structured fields."""
    if key and any(marker in key.lower() for marker in SENSITIVE_KEYS):
        return "[REDACTED]"
    if isinstance(value, str):
        sanitized = value
        for pattern, replacement in _REDACT_PATTERNS:
            sanitized = pattern.sub(replacement, sanitized)
        return sanitized
    if isinstance(value, dict):
        return {str(k): redact_value(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(item) for item in value]
    return value


class JsonLogFormatter(logging.Formatter):
    """Format log records as single-line UTC JSON objects with redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": redact_value(record.getMessage()),
        }
        correlation_id = getattr(record, "correlation_id", None)
        if correlation_id is not None:
            payload["correlation_id"] = str(correlation_id)
        extra = getattr(record, "structured_fields", None)
        if isinstance(extra, dict):
            for k, v in extra.items():
                payload[str(k)] = redact_value(v, key=str(k))
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def get_logger(name: str = "clashbolt") -> logging.Logger:
    """Return a logger attached to the ClashBolt structured JSON formatter."""
    logger = logging.getLogger(name)
    if not any(isinstance(h.formatter, JsonLogFormatter) for h in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        logger.addHandler(handler)
    if logger.level == logging.NOTSET:
        logger.setLevel(logging.INFO)
    return logger


def log_event(
    logger: logging.Logger,
    event: str,
    *,
    correlation_id: str | None = None,
    level: int = logging.INFO,
    **fields: Any,
) -> None:
    """Emit one redacted structured JSON log record."""
    logger.log(
        level,
        event,
        extra={
            "correlation_id": correlation_id,
            "structured_fields": fields,
        },
    )
