"""Gap A: Context engineering — conversation history management.

Provides structured context compression and quality scoring for LLM
interactions. Designed for agentic workloads where the agent's context
window must be managed to prevent token overflow while preserving
chronological message order and critical decision information.

No external dependencies — pure Python.
"""

import hashlib
import threading
from typing import Any


def estimate_tokens(text: str) -> int:
    """Conservative token estimator (~4 chars per token)."""
    return max(1, (len(text) + 3) // 4) if text else 0


def _message_priority(message: dict[str, Any]) -> int:
    """Score a message's retention priority (higher = keep longer)."""
    role = message.get("role", "")
    content = str(message.get("content", ""))
    content_len = len(content)

    if role == "system":
        return 5
    if role == "tool":
        return 5
    if any(
        kw in content.lower()
        for kw in ("error", "fail", "decision", "approved", "rejected")
    ):
        return 4
    if role == "user":
        return 3
    if content_len > 200:
        return 2
    return 1


def compress_history(
    messages: list[dict[str, Any]],
    *,
    max_tokens: int = 4096,
    preserve_last_n: int = 10,
) -> list[dict[str, Any]]:
    """Compress conversation history to fit within a token budget.

    Guarantees:
        - Never mutates caller's input list or message dicts.
        - Preserves chronological message order.
        - Always keeps system messages and the last ``preserve_last_n`` messages.
        - Prunes lowest-priority non-system historical messages first.
    """
    if max_tokens < 1:
        raise ValueError("max_tokens must be >= 1")
    if preserve_last_n < 0:
        raise ValueError("preserve_last_n must be >= 0")
    if not messages:
        return []

    copied = [dict(m) for m in messages]
    tokens = [estimate_tokens(str(m.get("content", ""))) for m in copied]
    total = sum(tokens)
    if total <= max_tokens:
        return copied

    n = len(copied)
    tail_start = max(0, n - preserve_last_n) if preserve_last_n > 0 else n
    keep = [True] * n

    # Candidates eligible for removal: indices < tail_start where role != "system".
    prunable_indices = [
        idx for idx in range(tail_start)
        if copied[idx].get("role") != "system"
    ]
    # Drop lowest priority first; on tie drop earlier messages first.
    prunable_indices.sort(key=lambda idx: (_message_priority(copied[idx]), idx))

    for idx in prunable_indices:
        if total <= max_tokens:
            break
        keep[idx] = False
        total -= tokens[idx]

    result = [copied[idx] for idx in range(n) if keep[idx]]
    kept_indices = [idx for idx in range(n) if keep[idx]]

    # If still over budget, truncate oversized prunable (historical non-system) messages.
    if total > max_tokens and len(result) > 1:
        for out_pos, orig_idx in enumerate(kept_indices):
            if total <= max_tokens:
                break
            if orig_idx >= tail_start or result[out_pos].get("role") == "system":
                continue
            content = str(result[out_pos].get("content", ""))
            msg_tokens = estimate_tokens(content)
            if msg_tokens > 100:
                excess = total - max_tokens
                chars_to_cut = min(excess * 4, len(content) // 2)
                mid = len(content) // 2
                half_cut = chars_to_cut // 2
                truncated = (
                    content[: mid - half_cut]
                    + "\n... [truncated] ...\n"
                    + content[mid + half_cut:]
                )
                result[out_pos]["content"] = truncated
                total -= msg_tokens - estimate_tokens(truncated)

    return result


def context_quality_score(
    messages: list[dict[str, Any]],
) -> dict[str, Any]:
    """Score the quality and health of a context window."""
    if not isinstance(messages, list):
        raise TypeError("messages must be a list")
    if not messages:
        return {
            "total_tokens": 0,
            "message_count": 0,
            "role_distribution": {},
            "avg_message_length": 0,
            "has_system_prompt": False,
            "priority_distribution": {},
            "context_hash": hashlib.sha256(b"").hexdigest(),
            "quality_score": 0.0,
        }

    total_tokens = 0
    role_dist: dict[str, int] = {}
    priority_dist: dict[int, int] = {}
    total_length = 0

    for m in messages:
        if not isinstance(m, dict):
            raise TypeError("Each message must be a dict")
        content_str = str(m.get("content", ""))
        total_tokens += estimate_tokens(content_str)
        role = str(m.get("role", "unknown"))
        role_dist[role] = role_dist.get(role, 0) + 1
        p = _message_priority(m)
        priority_dist[p] = priority_dist.get(p, 0) + 1
        total_length += len(content_str)

    has_system = "system" in role_dist
    avg_length = total_length / len(messages)

    score = 0.0
    if has_system:
        score += 0.2
    n = len(messages)
    if 5 <= n <= 50:
        score += 0.2
    elif n > 0:
        score += 0.1
    if len(role_dist) >= 2:
        score += 0.2
    elif len(role_dist) == 1:
        score += 0.05
    if 50 <= avg_length <= 500:
        score += 0.2
    elif avg_length > 0:
        score += 0.1
    if 100 <= total_tokens <= 8000:
        score += 0.2
    elif total_tokens > 0:
        score += 0.1

    content_blob = "\n".join(
        f"{m.get('role', '')}:{m.get('content', '')}" for m in messages
    )
    ctx_hash = hashlib.sha256(content_blob.encode("utf-8", errors="replace")).hexdigest()

    return {
        "total_tokens": total_tokens,
        "message_count": len(messages),
        "role_distribution": role_dist,
        "avg_message_length": round(avg_length, 1),
        "has_system_prompt": has_system,
        "priority_distribution": {str(k): v for k, v in sorted(priority_dist.items())},
        "context_hash": ctx_hash,
        "quality_score": round(score, 2),
    }


class ContextWindow:
    """Thread-safe sliding context window for agent interactions."""

    def __init__(
        self,
        max_tokens: int = 4096,
        preserve_last_n: int = 10,
    ) -> None:
        if max_tokens < 1:
            raise ValueError("max_tokens must be >= 1")
        if preserve_last_n < 0:
            raise ValueError("preserve_last_n must be >= 0")
        self._lock = threading.Lock()
        self._messages: list[dict[str, Any]] = []
        self._max_tokens = max_tokens
        self._preserve_last_n = preserve_last_n
        self._total_added = 0
        self._total_compressed = 0

    def add(self, message: dict[str, Any]) -> None:
        """Add a defensive copy of a message to the context window."""
        if not isinstance(message, dict):
            raise TypeError("message must be a dict")
        with self._lock:
            self._messages.append(dict(message))
            self._total_added += 1
            self._auto_compress()

    def _auto_compress(self) -> None:
        """Compress if over 90% of token budget."""
        total = sum(
            estimate_tokens(str(m.get("content", ""))) for m in self._messages
        )
        if total > self._max_tokens * 0.9:
            before = len(self._messages)
            self._messages = compress_history(
                self._messages,
                max_tokens=self._max_tokens,
                preserve_last_n=self._preserve_last_n,
            )
            self._total_compressed += max(0, before - len(self._messages))

    @property
    def messages(self) -> list[dict[str, Any]]:
        """Return a defensive copy of current messages."""
        with self._lock:
            return [dict(m) for m in self._messages]

    @property
    def token_count(self) -> int:
        with self._lock:
            return sum(
                estimate_tokens(str(m.get("content", "")))
                for m in self._messages
            )

    def quality(self) -> dict[str, Any]:
        """Return quality score for current context."""
        with self._lock:
            score = context_quality_score(self._messages)
            score["total_added"] = self._total_added
            score["total_compressed"] = self._total_compressed
            return score

    def clear(self) -> None:
        """Reset the context window."""
        with self._lock:
            self._messages.clear()

    def snapshot(self) -> dict[str, Any]:
        """Return a serializable snapshot for diagnostics."""
        with self._lock:
            return {
                "message_count": len(self._messages),
                "token_count": sum(
                    estimate_tokens(str(m.get("content", "")))
                    for m in self._messages
                ),
                "max_tokens": self._max_tokens,
                "total_added": self._total_added,
                "total_compressed": self._total_compressed,
            }
