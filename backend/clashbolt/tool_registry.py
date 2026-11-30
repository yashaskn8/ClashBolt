"""Gap B: Declarative tool registry with fail-closed validation and auth.

Provides a type-safe registry for agentic tool definitions. Tools are
registered declaratively, discovered at startup, and validated before
and after invocation. No external dependencies — pure Python.

Security contract:
    - Only tools with status=ENABLED can be called.
    - Input parameters are validated against the declared JSON schema
      (strict integer/number rejection for booleans, bounds, additionalProperties).
    - Return values are validated against the declared output schema.
    - Tools marked ``requires_operator=True`` fail closed unless
      ``caller_is_operator=True`` is explicitly asserted by backend auth.
"""

import threading
import time
from copy import deepcopy
from enum import Enum
from typing import Any


class ToolStatus(str, Enum):
    ENABLED = "ENABLED"
    DISABLED = "DISABLED"
    DEPRECATED = "DEPRECATED"


class ToolDefinition:
    """Immutable specification of a registered tool."""

    __slots__ = (
        "name",
        "description",
        "input_schema",
        "output_schema",
        "handler",
        "status",
        "requires_operator",
        "version",
        "tags",
        "_registered_at",
    )

    def __init__(
        self,
        *,
        name: str,
        description: str,
        input_schema: dict[str, Any] | None = None,
        output_schema: dict[str, Any] | None = None,
        handler: Any | None = None,
        status: ToolStatus = ToolStatus.ENABLED,
        requires_operator: bool = False,
        version: str = "1.0.0",
        tags: tuple[str, ...] = (),
    ) -> None:
        if not name or not isinstance(name, str) or any(ch.isspace() for ch in name):
            raise ValueError(f"Invalid tool name: {name!r}")
        if not isinstance(description, str) or not description.strip():
            raise ValueError("Tool description must be a non-empty string")
        self.name = name
        self.description = description
        self.input_schema = deepcopy(input_schema) if input_schema else {
            "type": "object", "properties": {},
        }
        self.output_schema = deepcopy(output_schema) if output_schema else {"type": "object"}
        self.handler = handler
        self.status = status
        self.requires_operator = bool(requires_operator)
        self.version = version
        self.tags = tuple(tags)
        self._registered_at = time.time()

    def to_dict(self) -> dict[str, Any]:
        """Serialize for API exposure (handler excluded)."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": deepcopy(self.input_schema),
            "output_schema": deepcopy(self.output_schema),
            "status": self.status.value,
            "requires_operator": self.requires_operator,
            "version": self.version,
            "tags": list(self.tags),
        }


class ToolValidationError(Exception):
    """Raised when tool input or output fails schema validation."""

    def __init__(self, tool_name: str, errors: list[str]) -> None:
        super().__init__(f"Validation failed for tool '{tool_name}': {errors}")
        self.tool_name = tool_name
        self.errors = errors


class ToolNotFoundError(Exception):
    """Raised when a requested tool is not registered."""

    def __init__(self, tool_name: str) -> None:
        super().__init__(f"Tool '{tool_name}' not found in registry")
        self.tool_name = tool_name


class ToolDisabledError(Exception):
    """Raised when a disabled or deprecated tool is called."""

    def __init__(self, tool_name: str, status: str) -> None:
        super().__init__(f"Tool '{tool_name}' is {status}")
        self.tool_name = tool_name
        self.status = status


class ToolAuthorizationError(PermissionError):
    """Raised when a privileged tool is invoked without operator authority."""

    def __init__(self, tool_name: str) -> None:
        super().__init__(f"Tool '{tool_name}' requires operator authorization")
        self.tool_name = tool_name


def _matches_type(value: Any, expected_type: str) -> bool:
    """Strict JSON-type check where bool does NOT count as integer/number."""
    if expected_type == "boolean":
        return isinstance(value, bool)
    if expected_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "object":
        return isinstance(value, dict)
    return True


def _validate_against_schema(
    data: Any,
    schema: dict[str, Any],
) -> list[str]:
    """Lightweight strict JSON-schema-subset validator.

    Rejects booleans disguised as integer/number, checks ``required``,
    ``additionalProperties: False``, ``enum``, string length bounds, and
    numeric range bounds.
    """
    errors: list[str] = []
    schema_type = schema.get("type")
    if schema_type == "object" and not isinstance(data, dict):
        errors.append(f"Expected object, got {type(data).__name__}")
        return errors
    if not isinstance(data, dict):
        return errors

    properties = schema.get("properties", {})
    required = set(schema.get("required", []))

    for key in required:
        if key not in data:
            errors.append(f"Missing required field: {key}")

    if schema.get("additionalProperties") is False:
        unknown = sorted(set(data.keys()) - set(properties.keys()))
        for key in unknown:
            errors.append(f"Unexpected field: {key}")

    for key, value in data.items():
        if key not in properties:
            continue
        prop_schema = properties[key]
        expected_type = prop_schema.get("type")
        if expected_type and not _matches_type(value, expected_type):
            errors.append(
                f"Field '{key}': expected {expected_type}, got {type(value).__name__}"
            )
            continue
        allowed = prop_schema.get("enum")
        if allowed is not None and value not in allowed:
            errors.append(f"Field '{key}': value {value!r} not in {allowed}")
        if isinstance(value, str):
            min_len = prop_schema.get("minLength")
            max_len = prop_schema.get("maxLength")
            if isinstance(min_len, int) and len(value) < min_len:
                errors.append(f"Field '{key}': length < minLength {min_len}")
            if isinstance(max_len, int) and len(value) > max_len:
                errors.append(f"Field '{key}': length > maxLength {max_len}")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            minimum = prop_schema.get("minimum")
            maximum = prop_schema.get("maximum")
            if minimum is not None and value < minimum:
                errors.append(f"Field '{key}': {value} < minimum {minimum}")
            if maximum is not None and value > maximum:
                errors.append(f"Field '{key}': {value} > maximum {maximum}")

    return errors


class ToolRegistry:
    """Thread-safe tool registry for agentic operations."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tools: dict[str, ToolDefinition] = {}
        self._call_counts: dict[str, int] = {}
        self._error_counts: dict[str, int] = {}

    def register(self, tool: ToolDefinition) -> None:
        """Register a tool definition. Overwrites if name exists."""
        with self._lock:
            self._tools[tool.name] = tool
            self._call_counts.setdefault(tool.name, 0)
            self._error_counts.setdefault(tool.name, 0)

    def unregister(self, name: str) -> bool:
        """Remove a tool. Returns True if it existed."""
        with self._lock:
            return self._tools.pop(name, None) is not None

    def get(self, name: str) -> ToolDefinition | None:
        """Look up a tool by name."""
        with self._lock:
            return self._tools.get(name)

    def discover(
        self,
        *,
        status: ToolStatus | None = None,
        tag: str | None = None,
    ) -> list[dict[str, Any]]:
        """List registered tools, optionally filtered by status or tag."""
        with self._lock:
            results = []
            for tool in self._tools.values():
                if status and tool.status != status:
                    continue
                if tag and tag not in tool.tags:
                    continue
                results.append(tool.to_dict())
            return results

    def validate_call(
        self,
        name: str,
        params: dict[str, Any],
    ) -> None:
        """Validate input parameters against the tool's input schema."""
        tool = self.get(name)
        if tool is None:
            raise ToolNotFoundError(name)
        if tool.status != ToolStatus.ENABLED:
            raise ToolDisabledError(name, tool.status.value)
        errors = _validate_against_schema(params, tool.input_schema)
        if errors:
            raise ToolValidationError(name, errors)

    def validate_result(
        self,
        name: str,
        result: Any,
    ) -> list[str]:
        """Validate a tool's output against its output schema."""
        tool = self.get(name)
        if tool is None:
            raise ToolNotFoundError(name)
        return _validate_against_schema(result, tool.output_schema)

    def invoke(
        self,
        name: str,
        params: dict[str, Any],
        *,
        caller_is_operator: bool = False,
    ) -> Any:
        """Authorize, validate input, execute, and validate output for a tool call."""
        tool = self.get(name)
        if tool is None:
            raise ToolNotFoundError(name)
        if tool.status != ToolStatus.ENABLED:
            raise ToolDisabledError(name, tool.status.value)
        if tool.requires_operator and not caller_is_operator:
            raise ToolAuthorizationError(name)
        errors = _validate_against_schema(params, tool.input_schema)
        if errors:
            raise ToolValidationError(name, errors)
        if tool.handler is None:
            raise RuntimeError(f"Tool '{name}' has no handler")
        with self._lock:
            self._call_counts[name] = self._call_counts.get(name, 0) + 1
        try:
            result = tool.handler(deepcopy(params))
            out_errors = _validate_against_schema(result, tool.output_schema)
            if out_errors:
                raise ToolValidationError(name, out_errors)
            return result
        except Exception:
            with self._lock:
                self._error_counts[name] = self._error_counts.get(name, 0) + 1
            raise

    def metrics(self) -> dict[str, Any]:
        """Return registry metrics for the diagnostics API."""
        with self._lock:
            return {
                "total_tools": len(self._tools),
                "enabled": sum(
                    1 for t in self._tools.values()
                    if t.status == ToolStatus.ENABLED
                ),
                "call_counts": dict(self._call_counts),
                "error_counts": dict(self._error_counts),
            }


# ---------------------------------------------------------------------------
# Global singleton
# ---------------------------------------------------------------------------
_REGISTRY_LOCK = threading.Lock()
_REGISTRY: ToolRegistry | None = None


def get_tool_registry() -> ToolRegistry:
    """Return the global tool registry singleton."""
    global _REGISTRY
    with _REGISTRY_LOCK:
        if _REGISTRY is None:
            _REGISTRY = ToolRegistry()
        return _REGISTRY
