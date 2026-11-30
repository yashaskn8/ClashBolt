"""Tests for clashbolt.tool_registry — declarative tool registry."""

import threading

import clashbolt.tool_registry as _tr_mod
import pytest
from clashbolt.tool_registry import (
    _REGISTRY_LOCK,
    ToolAuthorizationError,
    ToolDefinition,
    ToolDisabledError,
    ToolNotFoundError,
    ToolRegistry,
    ToolStatus,
    ToolValidationError,
    _validate_against_schema,
    get_tool_registry,
)


@pytest.fixture(autouse=True)
def _reset_global_registry():
    """Reset the global singleton before each test."""
    with _REGISTRY_LOCK:
        _tr_mod._REGISTRY = None
    yield


# ---------------------------------------------------------------------------
# ToolDefinition
# ---------------------------------------------------------------------------
class TestToolDefinition:
    def test_basic_creation(self):
        td = ToolDefinition(name="list-plans", description="List plans")
        assert td.name == "list-plans"
        assert td.description == "List plans"
        assert td.status == ToolStatus.ENABLED
        assert td.requires_operator is False
        assert td.version == "1.0.0"

    def test_full_creation(self):
        td = ToolDefinition(
            name="run-experiment",
            description="Run an experiment",
            input_schema={
                "type": "object",
                "properties": {"plan_id": {"type": "string"}},
                "required": ["plan_id"],
            },
            output_schema={"type": "object"},
            handler=lambda p: {"ok": True},
            status=ToolStatus.DISABLED,
            requires_operator=True,
            version="2.1.0",
            tags=("experiment", "execution"),
        )
        assert td.requires_operator is True
        assert td.status == ToolStatus.DISABLED
        assert td.tags == ("experiment", "execution")

    def test_invalid_name_empty(self):
        with pytest.raises(ValueError, match="Invalid tool name"):
            ToolDefinition(name="", description="d")

    def test_invalid_name_spaces(self):
        with pytest.raises(ValueError, match="Invalid tool name"):
            ToolDefinition(name="bad name", description="d")

    def test_to_dict(self):
        td = ToolDefinition(
            name="t", description="d", tags=("a", "b"),
        )
        d = td.to_dict()
        assert d["name"] == "t"
        assert d["tags"] == ["a", "b"]
        assert "handler" not in d


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------
class TestSchemaValidation:
    def test_valid_object(self):
        schema = {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        }
        assert _validate_against_schema({"name": "test"}, schema) == []

    def test_missing_required(self):
        schema = {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        }
        errors = _validate_against_schema({}, schema)
        assert any("Missing required" in e for e in errors)

    def test_wrong_type(self):
        schema = {
            "type": "object",
            "properties": {"count": {"type": "integer"}},
        }
        errors = _validate_against_schema({"count": "not-int"}, schema)
        assert any("expected integer" in e for e in errors)

    def test_enum_violation(self):
        schema = {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["fast", "slow"]},
            },
        }
        errors = _validate_against_schema({"mode": "medium"}, schema)
        assert any("not in" in e for e in errors)

    def test_non_object_input(self):
        schema = {"type": "object"}
        errors = _validate_against_schema("not-a-dict", schema)
        assert any("Expected object" in e for e in errors)


# ---------------------------------------------------------------------------
# ToolRegistry
# ---------------------------------------------------------------------------
class TestToolRegistry:
    def test_register_and_get(self):
        reg = ToolRegistry()
        td = ToolDefinition(name="t1", description="d1")
        reg.register(td)
        assert reg.get("t1") is td

    def test_get_missing(self):
        reg = ToolRegistry()
        assert reg.get("nonexistent") is None

    def test_unregister(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(name="t1", description="d1"))
        assert reg.unregister("t1") is True
        assert reg.get("t1") is None
        assert reg.unregister("t1") is False

    def test_discover_all(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(name="a", description="da"))
        reg.register(ToolDefinition(name="b", description="db"))
        tools = reg.discover()
        assert len(tools) == 2

    def test_discover_by_status(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(name="a", description="d", status=ToolStatus.ENABLED))
        reg.register(ToolDefinition(name="b", description="d", status=ToolStatus.DISABLED))
        enabled = reg.discover(status=ToolStatus.ENABLED)
        assert len(enabled) == 1
        assert enabled[0]["name"] == "a"

    def test_discover_by_tag(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(name="a", description="d", tags=("plan",)))
        reg.register(ToolDefinition(name="b", description="d", tags=("exec",)))
        plans = reg.discover(tag="plan")
        assert len(plans) == 1
        assert plans[0]["name"] == "a"

    def test_validate_call_ok(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(
            name="t1", description="d",
            input_schema={
                "type": "object",
                "properties": {"x": {"type": "integer"}},
                "required": ["x"],
            },
        ))
        reg.validate_call("t1", {"x": 42})  # Should not raise.

    def test_validate_call_not_found(self):
        reg = ToolRegistry()
        with pytest.raises(ToolNotFoundError):
            reg.validate_call("missing", {})

    def test_validate_call_disabled(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(
            name="t1", description="d", status=ToolStatus.DISABLED,
        ))
        with pytest.raises(ToolDisabledError):
            reg.validate_call("t1", {})

    def test_validate_call_invalid_params(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(
            name="t1", description="d",
            input_schema={
                "type": "object",
                "properties": {"x": {"type": "integer"}},
                "required": ["x"],
            },
        ))
        with pytest.raises(ToolValidationError):
            reg.validate_call("t1", {})

    def test_invoke_success(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(
            name="echo", description="d",
            handler=lambda p: {"echoed": p.get("msg")},
        ))
        result = reg.invoke("echo", {"msg": "hello"})
        assert result == {"echoed": "hello"}
        m = reg.metrics()
        assert m["call_counts"]["echo"] == 1
        assert m["error_counts"]["echo"] == 0

    def test_invoke_handler_error(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(
            name="fail", description="d",
            handler=lambda p: 1 / 0,
        ))
        with pytest.raises(ZeroDivisionError):
            reg.invoke("fail", {})
        m = reg.metrics()
        assert m["error_counts"]["fail"] == 1

    def test_invoke_no_handler(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(name="noop", description="d"))
        with pytest.raises(RuntimeError, match="no handler"):
            reg.invoke("noop", {})

    def test_metrics(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(name="a", description="d"))
        reg.register(ToolDefinition(name="b", description="d", status=ToolStatus.DISABLED))
        m = reg.metrics()
        assert m["total_tools"] == 2
        assert m["enabled"] == 1


# ---------------------------------------------------------------------------
# Global singleton
# ---------------------------------------------------------------------------
class TestGlobalRegistry:
    def test_singleton(self):
        r1 = get_tool_registry()
        r2 = get_tool_registry()
        assert r1 is r2

    def test_thread_safety(self):
        """Concurrent registry access must not crash."""
        errors: list[Exception] = []
        reg = get_tool_registry()

        def worker(idx):
            try:
                td = ToolDefinition(name=f"tool-{idx}", description=f"d-{idx}")
                reg.register(td)
                reg.discover()
                reg.get(f"tool-{idx}")
                reg.metrics()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors


class TestToolRegistryHardening:
    def test_bool_rejected_for_integer_and_number(self):
        schema = {
            "type": "object",
            "properties": {
                "steps": {"type": "integer", "minimum": 1, "maximum": 10},
                "ratio": {"type": "number"},
            },
            "additionalProperties": False,
        }
        int_errs = _validate_against_schema({"steps": True}, schema)
        num_errs = _validate_against_schema({"ratio": False}, schema)
        assert any("expected integer" in e for e in int_errs)
        assert any("expected number" in e for e in num_errs)
        assert any("Unexpected field" in e for e in _validate_against_schema({"extra": 1}, schema))
        assert any("< minimum" in e for e in _validate_against_schema({"steps": 0}, schema))

    def test_requires_operator_fails_closed_without_authority(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(
            name="priv-op",
            description="Operator-only tool",
            requires_operator=True,
            handler=lambda p: {"ok": True},
        ))
        with pytest.raises(ToolAuthorizationError):
            reg.invoke("priv-op", {})
        assert reg.invoke("priv-op", {}, caller_is_operator=True) == {"ok": True}

    def test_output_schema_violation_raises_and_counts_error(self):
        reg = ToolRegistry()
        reg.register(ToolDefinition(
            name="bad-out",
            description="Returns wrong output",
            output_schema={
                "type": "object",
                "properties": {"count": {"type": "integer"}},
                "required": ["count"],
            },
            handler=lambda p: {"count": "not-an-int"},
        ))
        with pytest.raises(ToolValidationError):
            reg.invoke("bad-out", {})
        assert reg.metrics()["error_counts"]["bad-out"] == 1
