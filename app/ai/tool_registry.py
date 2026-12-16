"""Narrowly scoped AI tool registry with deterministic permission enforcement.

Read-only tools run immediately and return redacted, size-bounded JSON.
Write and admin_write tools NEVER execute directly from the language model:
calling them queues a PENDING approval request in ``approval_service`` and
returns ``{"status": "approval_required", ...}``.
"""
from __future__ import annotations

import inspect
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from app.ai import approval_service
from app.ai import conversation_service as conv
from app.ai.ai_security import is_forbidden_operation, redact_secrets

PermissionLevel = Literal["read", "write", "admin_write"]


class ToolRegistryError(ValueError):
    """Raised when a tool is unknown, disabled, forbidden, or receives invalid input."""


@dataclass(frozen=True)
class AIToolSpec:
    name: str
    description: str
    module: str
    permission: PermissionLevel
    args_schema: type[BaseModel]
    handler: Callable[[BaseModel, str], Any]
    preview_builder: Callable[[BaseModel], str] | None = None
    enabled_by_default: bool = True


_JSON_TYPE_MAP = {
    "string": "string",
    "integer": "integer",
    "number": "number",
    "boolean": "boolean",
    "array": "array",
    "object": "object",
}


def _smolagents_inputs_from_model(model_cls: type[BaseModel]) -> dict[str, dict[str, Any]]:
    schema = model_cls.model_json_schema()
    props = schema.get("properties", {})
    required = set(schema.get("required", []))
    inputs: dict[str, dict[str, Any]] = {}
    for name, info in props.items():
        json_type = info.get("type")
        if not json_type and "anyOf" in info:
            non_null = [t.get("type") for t in info["anyOf"] if t.get("type") not in (None, "null")]
            json_type = non_null[0] if non_null else "string"
        entry: dict[str, Any] = {
            "type": _JSON_TYPE_MAP.get(json_type or "string", "string"),
            "description": info.get("description") or name.replace("_", " "),
        }
        if name not in required:
            entry["nullable"] = True
        inputs[name] = entry
    return inputs


class ToolRegistry:
    """Registry enforcing allowlists, Pydantic validation, and human approvals."""

    def __init__(self):
        self._tools: dict[str, AIToolSpec] = {}
        self._enabled: dict[str, bool] = {}

    def register(self, spec: AIToolSpec) -> None:
        if spec.name in self._tools:
            raise ToolRegistryError(f"Duplicate AI tool name: {spec.name}")
        forbidden, reason = is_forbidden_operation(spec.name)
        if forbidden:
            raise ToolRegistryError(reason or "Forbidden tool name.")
        self._tools[spec.name] = spec
        self._enabled[spec.name] = bool(spec.enabled_by_default)

    def set_enabled(self, name: str, enabled: bool) -> None:
        if name not in self._tools:
            raise ToolRegistryError(f"Unknown AI tool: {name}")
        self._enabled[name] = bool(enabled)

    def is_enabled(self, name: str) -> bool:
        return bool(self._enabled.get(name, False))

    def get(self, name: str) -> AIToolSpec | None:
        return self._tools.get(name)

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "module": spec.module,
                "permission": spec.permission,
                "enabled": self._enabled.get(spec.name, False),
                "requires_approval": spec.permission != "read",
                "requires_admin": spec.permission == "admin_write",
            }
            for spec in sorted(self._tools.values(), key=lambda s: (s.module, s.permission, s.name))
        ]

    def invoke(
        self,
        name: str,
        raw_args: dict[str, Any] | None = None,
        *,
        actor: str = "ai_assistant",
        conversation_id: int | None = None,
        allow_write_proposals: bool = True,
        approved_execution: bool = False,
    ) -> dict[str, Any]:
        """Validate args and run read tools or queue write tools for human approval."""
        spec = self._tools.get(name)
        if spec is None:
            conv.log_activity(
                "TOOL_BLOCKED", tool_name=name, status="BLOCKED",
                detail="Unknown or disallowed tool requested.",
            )
            raise ToolRegistryError(f"Tool '{name}' is not allowed or does not exist.")
        if not self._enabled.get(name, False) and not approved_execution:
            conv.log_activity(
                "TOOL_BLOCKED", module=spec.module, tool_name=name, status="BLOCKED",
                detail="Tool is disabled.",
            )
            raise ToolRegistryError(f"Tool '{name}' is currently disabled.")

        try:
            validated = spec.args_schema.model_validate(raw_args or {})
        except ValidationError as exc:
            msg = exc.errors()[0]["msg"] if exc.errors() else str(exc)
            conv.log_activity(
                "TOOL_INVALID_ARGS", module=spec.module, tool_name=name, status="INVALID",
                detail=redact_secrets(msg),
            )
            raise ToolRegistryError(f"Invalid arguments for '{name}': {msg}") from exc

        # Write and admin_write tools ALWAYS require approval before running.
        if spec.permission != "read" and not approved_execution:
            if not allow_write_proposals:
                conv.log_activity(
                    "TOOL_BLOCKED", module=spec.module, tool_name=name, status="BLOCKED",
                    detail="Write proposals disabled in settings.",
                )
                return {
                    "status": "blocked",
                    "tool": name,
                    "message": "Write proposals are disabled in AI Settings.",
                }
            dumped = validated.model_dump(mode="json")
            preview = (
                spec.preview_builder(validated)
                if spec.preview_builder
                else f"Action: {name}\nModule: {spec.module}\nDetails: {json.dumps(dumped, ensure_ascii=False, indent=2)}"
            )
            approval_id = approval_service.create_approval_request(
                tool_name=name,
                module=spec.module,
                permission=spec.permission,
                args=dumped,
                preview_text=preview,
                conversation_id=conversation_id,
                requested_by=actor,
            )
            return {
                "status": "approval_required",
                "approval_id": approval_id,
                "tool": name,
                "module": spec.module,
                "permission": spec.permission,
                "preview": preview,
                "message": (
                    f"Action queued for human approval (ID #{approval_id}). "
                    "Review and confirm in the Pending Approvals panel."
                ),
            }

        started = time.monotonic()
        try:
            data = spec.handler(validated, actor)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            serialized = redact_secrets(json.dumps(data, ensure_ascii=False, default=str))
            conv.log_activity(
                "TOOL_EXECUTED", module=spec.module, tool_name=name, status="OK",
                duration_ms=elapsed_ms, char_count=len(serialized),
                detail=f"permission={spec.permission} actor={actor}",
            )
            return {"status": "ok", "tool": name, "data": json.loads(serialized)}
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            err = redact_secrets(str(exc))
            conv.log_activity(
                "TOOL_FAILED", module=spec.module, tool_name=name, status="FAILED",
                duration_ms=elapsed_ms, detail=err,
            )
            raise ToolRegistryError(err) from exc

    def execute_approved(self, name: str, args: dict[str, Any], actor: str) -> Any:
        """Internal callback used strictly by ``approval_service.approve_and_execute``."""
        outcome = self.invoke(name, args, actor=actor, approved_execution=True)
        return outcome.get("data")

    def to_smolagents_tools(self, *, conversation_id: int | None = None,
                            allow_write_proposals: bool = True) -> list[Any]:
        """Build real ``smolagents.Tool`` wrappers for every currently enabled tool."""
        try:
            from smolagents import Tool
        except ImportError as exc:
            raise ToolRegistryError(
                "smolagents is not installed. Run: python requirements.py --ai"
            ) from exc

        registry = self
        wrapped: list[Any] = []
        for spec in self._tools.values():
            if not self._enabled.get(spec.name, False):
                continue
            tool_spec = spec
            tool_inputs = _smolagents_inputs_from_model(tool_spec.args_schema)
            param_names = list(tool_inputs.keys())

            def _make_forward(bound_spec, names, inputs_spec):
                def _forward(self, *args, **kwargs):
                    bound = dict(zip(names, args))
                    bound.update(kwargs)
                    cleaned = {k: v for k, v in bound.items() if v is not None}
                    try:
                        res = registry.invoke(
                            bound_spec.name,
                            cleaned,
                            conversation_id=conversation_id,
                            allow_write_proposals=allow_write_proposals,
                        )
                    except ToolRegistryError as exc:
                        res = {"status": "error", "tool": bound_spec.name, "error": str(exc)}
                    return redact_secrets(json.dumps(res, ensure_ascii=False, default=str))

                params = [inspect.Parameter("self", inspect.Parameter.POSITIONAL_OR_KEYWORD)]
                for pname in names:
                    params.append(
                        inspect.Parameter(
                            pname,
                            inspect.Parameter.POSITIONAL_OR_KEYWORD,
                            default=None if inputs_spec[pname].get("nullable") else inspect.Parameter.empty,
                        )
                    )
                _forward.__signature__ = inspect.Signature(params)
                return _forward

            class _BoundTool(Tool):
                name = tool_spec.name
                description = tool_spec.description + (
                    " (REQUIRES HUMAN APPROVAL: returns a pending approval request, never mutates immediately.)"
                    if tool_spec.permission != "read"
                    else ""
                )
                inputs = tool_inputs
                output_type = "string"
                forward = _make_forward(tool_spec, param_names, tool_inputs)

            _BoundTool.__name__ = f"AAMSTool_{tool_spec.name}"
            wrapped.append(_BoundTool())
        return wrapped
