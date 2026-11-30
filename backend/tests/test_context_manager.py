"""Tests for clashbolt.context_manager — context engineering primitives."""

import threading

import pytest
from clashbolt.context_manager import (
    ContextWindow,
    _message_priority,
    compress_history,
    context_quality_score,
    estimate_tokens,
)


# ---------------------------------------------------------------------------
# estimate_tokens
# ---------------------------------------------------------------------------
class TestEstimateTokens:
    def test_empty_string(self):
        assert estimate_tokens("") == 0

    def test_short_string(self):
        assert estimate_tokens("hi") >= 1

    def test_long_string(self):
        text = "a" * 400
        tokens = estimate_tokens(text)
        assert 90 <= tokens <= 110  # ~100 tokens for 400 chars


# ---------------------------------------------------------------------------
# _message_priority
# ---------------------------------------------------------------------------
class TestMessagePriority:
    def test_system_highest(self):
        assert _message_priority({"role": "system", "content": "you are helpful"}) == 5

    def test_tool_highest(self):
        assert _message_priority({"role": "tool", "content": "{}"}) == 5

    def test_error_content_high(self):
        p = _message_priority({"role": "assistant", "content": "Error: timeout"})
        assert p == 4

    def test_user_message(self):
        assert _message_priority({"role": "user", "content": "hello"}) == 3

    def test_long_assistant(self):
        p = _message_priority({"role": "assistant", "content": "x" * 300})
        assert p == 2

    def test_short_filler(self):
        p = _message_priority({"role": "assistant", "content": "ok"})
        assert p == 1


# ---------------------------------------------------------------------------
# compress_history
# ---------------------------------------------------------------------------
class TestCompressHistory:
    def test_empty_input(self):
        assert compress_history([]) == []

    def test_under_budget_returns_copy(self):
        msgs = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ]
        result = compress_history(msgs, max_tokens=10000)
        assert len(result) == 2
        assert result is not msgs  # Should be a copy.

    def test_compresses_over_budget(self):
        msgs = [
            {"role": "system", "content": "system prompt"},
        ]
        # Add 50 filler messages that are long enough to blow the budget.
        for i in range(50):
            msgs.append({"role": "assistant", "content": f"filler message {i} " * 20})
        # Add 5 recent important messages.
        for i in range(5):
            msgs.append({"role": "user", "content": f"important question {i}"})

        result = compress_history(msgs, max_tokens=200, preserve_last_n=5)
        # Must be smaller than original.
        assert len(result) < len(msgs)
        # System message preserved.
        assert any(m.get("role") == "system" for m in result)
        # Last 5 preserved.
        last_5 = [m["content"] for m in result[-5:]]
        assert all("important question" in c for c in last_5)

    def test_preserves_system_messages(self):
        msgs = [
            {"role": "system", "content": "you are helpful " * 20},
            *[{"role": "assistant", "content": f"filler {i} " * 50} for i in range(20)],
            {"role": "user", "content": "last question"},
        ]
        result = compress_history(msgs, max_tokens=300, preserve_last_n=1)
        roles = [m["role"] for m in result]
        assert "system" in roles


# ---------------------------------------------------------------------------
# context_quality_score
# ---------------------------------------------------------------------------
class TestContextQualityScore:
    def test_empty_input(self):
        score = context_quality_score([])
        assert score["total_tokens"] == 0
        assert score["quality_score"] == 0.0
        assert score["message_count"] == 0

    def test_good_context(self):
        msgs = [
            {"role": "system", "content": "You are a helpful assistant. " * 5},
            *[{"role": "user", "content": f"Question {i}: " + "detail " * 20} for i in range(5)],
            *[
                {"role": "assistant", "content": f"Answer {i}: " + "explanation " * 30}
                for i in range(5)
            ],
        ]
        score = context_quality_score(msgs)
        assert score["quality_score"] >= 0.6
        assert score["has_system_prompt"] is True
        assert score["message_count"] == 11
        assert len(score["context_hash"]) == 64

    def test_role_distribution(self):
        msgs = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ]
        score = context_quality_score(msgs)
        assert score["role_distribution"]["user"] == 1
        assert score["role_distribution"]["assistant"] == 1

    def test_deterministic_hash(self):
        msgs = [{"role": "user", "content": "test"}]
        s1 = context_quality_score(msgs)
        s2 = context_quality_score(msgs)
        assert s1["context_hash"] == s2["context_hash"]


# ---------------------------------------------------------------------------
# ContextWindow
# ---------------------------------------------------------------------------
class TestContextWindow:
    def test_add_and_messages(self):
        cw = ContextWindow(max_tokens=10000)
        cw.add({"role": "user", "content": "hello"})
        assert len(cw.messages) == 1
        assert cw.messages[0]["content"] == "hello"

    def test_messages_returns_copy(self):
        cw = ContextWindow(max_tokens=10000)
        cw.add({"role": "user", "content": "hi"})
        m1 = cw.messages
        m1.clear()
        assert len(cw.messages) == 1

    def test_auto_compresses(self):
        cw = ContextWindow(max_tokens=100, preserve_last_n=2)
        for i in range(50):
            cw.add({"role": "assistant", "content": f"message {i} " * 10})
        # After auto-compression, should have fewer messages.
        assert len(cw.messages) < 50

    def test_token_count(self):
        cw = ContextWindow(max_tokens=10000)
        cw.add({"role": "user", "content": "a" * 100})
        assert cw.token_count > 0

    def test_quality(self):
        cw = ContextWindow(max_tokens=10000)
        cw.add({"role": "system", "content": "system prompt"})
        cw.add({"role": "user", "content": "hello"})
        q = cw.quality()
        assert "quality_score" in q
        assert "total_added" in q
        assert q["total_added"] == 2

    def test_clear(self):
        cw = ContextWindow(max_tokens=10000)
        cw.add({"role": "user", "content": "hi"})
        cw.clear()
        assert len(cw.messages) == 0

    def test_snapshot(self):
        cw = ContextWindow(max_tokens=4096)
        cw.add({"role": "user", "content": "hi"})
        snap = cw.snapshot()
        assert snap["message_count"] == 1
        assert snap["max_tokens"] == 4096
        assert snap["total_added"] == 1

    def test_thread_safety(self):
        """Concurrent add must not crash."""
        cw = ContextWindow(max_tokens=5000, preserve_last_n=5)
        errors: list[Exception] = []

        def writer(offset):
            try:
                for i in range(20):
                    cw.add({"role": "user", "content": f"msg-{offset}-{i}"})
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=writer, args=(j,)) for j in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
        assert cw.snapshot()["total_added"] == 80


class TestContextHardening:
    def test_compress_preserves_chronological_order_and_never_mutates_caller(self):
        orig = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "u1 error detail " * 30},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "u2 decision detail " * 30},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "recent"},
        ]
        snapshot = [dict(m) for m in orig]
        compressed = compress_history(orig, max_tokens=180, preserve_last_n=1)
        assert orig == snapshot  # caller input untouched
        assert compressed[-1]["content"] == "recent"
        contents = [m["content"] for m in compressed]
        if any("u1 error" in c for c in contents) and any("u2 decision" in c for c in contents):
            u1_i = next(i for i, c in enumerate(contents) if "u1 error" in c)
            u2_i = next(i for i, c in enumerate(contents) if "u2 decision" in c)
            assert u1_i < u2_i  # chronological order preserved

    def test_rejects_invalid_bounds_and_non_dict(self):
        with pytest.raises(ValueError, match="max_tokens"):
            compress_history([], max_tokens=0)
        with pytest.raises(ValueError, match="preserve_last_n"):
            compress_history([], preserve_last_n=-1)
        with pytest.raises(TypeError, match="dict"):
            context_quality_score(["bad"])  # type: ignore[list-item]
        with pytest.raises(ValueError, match="max_tokens"):
            ContextWindow(max_tokens=0)
