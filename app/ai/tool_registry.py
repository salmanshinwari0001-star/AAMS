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
from app.ai.authorization import (
    ACTION_READ,
    arguments_fingerprint,
    get_authorization_service,
)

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
    # Phase 5 additions: deterministic authorization + audit metadata.
    action_category: str = ACTION_READ
    sensitive: bool = False
    target_builder: Callable[[BaseModel], tuple[str | None, str | None]] | None = None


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
                "action_category": spec.action_category,
                "sensitive": bool(spec.sensitive),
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
        approved_by: str | None = None,
    ) -> dict[str, Any]:
        """Validate args, enforce authorization, and run reads or queue writes.

        Deterministic controls (never model-decided):
        1. The tool must exist in the allowlist and be enabled.
        2. Arguments are validated by strict Pydantic schemas (``extra="forbid"``).
        3. ``AdminAuthorizationService`` decides whether the caller may run a
           sensitive read tool (fee/finance/payroll/communication data requires a
           configured Administrator).
        4. Write/admin_write tools never execute here: they queue a PENDING
           approval request. Only ``execute_approved`` (called by the human
           approval workflow with the confirming administrator) runs them.
        5. Every call is recorded in ``ai_tool_executions`` / ``ai_execution_audit``.
        """
        spec = self._tools.get(name)
        if spec is None:
            conv.log_activity(
                "TOOL_BLOCKED", tool_name=name, status="BLOCKED",
                detail="Unknown or disallowed tool requested.",
            )
            conv.record_tool_execution(
                tool_name=str(name)[:80], action_category="BLOCKED", status="BLOCKED",
                conversation_id=conversation_id, error_code="UNKNOWN_TOOL",
                detail="Unknown or disallowed tool requested.",
            )
            raise ToolRegistryError(f"Tool '{name}' is not allowed or does not exist.")
        target_type, target_id = self._target(spec, raw_args or {})
        authorization_service = get_authorization_service()
        admin_id = authorization_service.authenticated_administrator_id()
        if not self._enabled.get(name, False) and not approved_execution:
            conv.log_activity(
                "TOOL_BLOCKED", module=spec.module, tool_name=name, status="BLOCKED",
                detail="Tool is disabled.",
            )
            conv.record_tool_execution(
                tool_name=name, action_category=spec.action_category, status="BLOCKED",
                conversation_id=conversation_id, actor_administrator_id=admin_id,
                permission=spec.permission, target_entity_type=target_type,
                target_entity_id=target_id, error_code="TOOL_DISABLED",
                detail="Tool is disabled in the registry.",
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
            conv.record_tool_execution(
                tool_name=name, action_category=spec.action_category, status="REJECTED",
                conversation_id=conversation_id, actor_administrator_id=admin_id,
                permission=spec.permission, target_entity_type=target_type,
                target_entity_id=target_id, error_code="INVALID_ARGUMENTS",
                detail=f"Invalid arguments: {msg}",
            )
            raise ToolRegistryError(f"Invalid arguments for '{name}': {msg}") from exc

        target_type, target_id = self._target(spec, validated)

        # Deterministic authorization for read tools (write tools are queued, not executed).
        if spec.permission == "read":
            decision = authorization_service.check_read(module=spec.module, sensitive=bool(spec.sensitive))
            if not decision.allowed:
                conv.log_activity(
                    "TOOL_BLOCKED", module=spec.module, tool_name=name, status="BLOCKED",
                    detail="Administrator authorization required for sensitive read.",
                )
                conv.record_tool_execution(
                    tool_name=name, action_category=spec.action_category, status="BLOCKED",
                    conversation_id=conversation_id, actor_administrator_id=None,
                    permission=spec.permission, target_entity_type=target_type,
                    target_entity_id=target_id, error_code="ADMIN_AUTHORIZATION_REQUIRED",
                    detail=decision.reason,
                )
                raise ToolRegistryError(decision.reason)

        # Write and admin_write tools ALWAYS require approval before running.
        if spec.permission != "read" and not approved_execution:
            if not allow_write_proposals:
                conv.log_activity(
                    "TOOL_BLOCKED", module=spec.module, tool_name=name, status="BLOCKED",
                    detail="Write proposals disabled in settings.",
                )
                conv.record_tool_execution(
                    tool_name=name, action_category=spec.action_category, status="BLOCKED",
                    conversation_id=conversation_id, actor_administrator_id=admin_id,
                    permission=spec.permission, target_entity_type=target_type,
                    target_entity_id=target_id, error_code="WRITE_PROPOSALS_DISABLED",
                    detail="Write proposals are disabled in AI Settings.",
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
            conv.record_tool_execution(
                tool_name=name, action_category=spec.action_category, status="QUEUED",
                conversation_id=conversation_id, actor_administrator_id=admin_id,
                permission=spec.permission, target_entity_type=target_type,
                target_entity_id=target_id, approval_status="PENDING",
                approval_id=approval_id, error_code=None,
                parameters=_audit_parameters(validated, spec),
                detail=f"approval_id={approval_id} permission={spec.permission}",
            )
            return {
                "status": "approval_required",
                "approval_id": approval_id,
                "tool": name,
                "module": spec.module,
                "permission": spec.permission,
                "action_category": spec.action_category,
                "preview": preview,
                "message": (
                    f"Action queued for human approval (ID #{approval_id}). "
                    "Review and confirm in the Pending Approvals panel."
                ),
            }

        # --- Execution path (read tools, or an approved write executed by a human) ---
        if spec.permission != "read" and approved_execution and not approved_by:
            conv.record_tool_execution(
                tool_name=name, action_category=spec.action_category, status="BLOCKED",
                conversation_id=conversation_id, actor_administrator_id=admin_id,
                permission=spec.permission, target_entity_type=target_type,
                target_entity_id=target_id, error_code="NO_HUMAN_APPROVER",
                detail="Approved execution requires the confirming human administrator name.",
            )
            raise ToolRegistryError(
                "Write tools require an explicit human approver; AI cannot execute its own action."
            )

        execution_id = conv.record_tool_execution(
            tool_name=name,
            action_category=spec.action_category,
            status="RUNNING",
            conversation_id=conversation_id,
            actor_administrator_id=admin_id,
            permission=spec.permission,
            target_entity_type=target_type,
            target_entity_id=target_id,
            arguments_fingerprint=arguments_fingerprint(validated.model_dump(mode="json")),
            parameters=_audit_parameters(validated, spec),
            approval_status="APPROVED" if approved_execution and spec.permission != "read" else None,
            detail=f"permission={spec.permission} actor={actor}",
        )
        started = time.monotonic()
        try:
            data = spec.handler(validated, approved_by or actor)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            serialized = redact_secrets(json.dumps(data, ensure_ascii=False, default=str))
            conv.log_activity(
                "TOOL_EXECUTED", module=spec.module, tool_name=name, status="OK",
                duration_ms=elapsed_ms, char_count=len(serialized),
                detail=f"permission={spec.permission} actor={approved_by or actor}",
            )
            conv.complete_tool_execution(
                execution_id, status="EXECUTED",
                approval_status="APPROVED" if approved_execution and spec.permission != "read" else None,
                detail=f"permission={spec.permission} actor={approved_by or actor}",
            )
            return {"status": "ok", "tool": name, "data": json.loads(serialized)}
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            err = redact_secrets(str(exc))
            conv.log_activity(
                "TOOL_FAILED", module=spec.module, tool_name=name, status="FAILED",
                duration_ms=elapsed_ms, detail=err,
            )
            conv.complete_tool_execution(
                execution_id, status="FAILED", error_code=type(exc).__name__,
                detail=err,
            )
            raise ToolRegistryError(err) from exc

    @staticmethod
    def _target(spec: AIToolSpec, values: Any) -> tuple[str | None, str | None]:
        """Best-effort (entity_type, entity_id) for the execution audit trail."""
        if spec.target_builder is not None:
            try:
                if isinstance(values, BaseModel):
                    return spec.target_builder(values)
            except Exception:  # noqa: BLE001 -- audit metadata must never break a tool
                return (spec.module, None)
            return (spec.module, None)
        entity_type = spec.module
        entity_id = None
        if isinstance(values, dict):
            for key in ("student_id", "teacher_id", "enrollment_id", "result_id", "message_id", "export_id"):
                if values.get(key) is not None:
                    entity_id = str(values[key])
                    break
        return (entity_type, entity_id)

    def execute_approved(self, name: str, args: dict[str, Any], actor: str) -> Any:
        """Internal callback used strictly by ``approval_service.approve_and_execute``.

        ``actor`` is the confirming human administrator recorded by the approval
        workflow; the AI assistant itself can never reach this method.
        """
        outcome = self.invoke(name, args, actor=actor, approved_execution=True, approved_by=actor)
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

_SENSITIVE_PARAM_KEYS = {"query", "phone", "email", "notes", "reason", "description", "body", "message"}


def _audit_parameters(validated: BaseModel, spec: AIToolSpec) -> dict[str, Any]:
    """Return an allow-listed, privacy-minimized argument snapshot for audit.

    Free-text fields that may contain personal data are replaced by a short
    fingerprint so the audit trail never accumulates student names or notes.
    """
    dumped = validated.model_dump(mode="json")
    safe: dict[str, Any] = {}
    for key, value in dumped.items():
        if key in _SENSITIVE_PARAM_KEYS and value not in (None, ""):
            safe[key] = f"<redacted:{arguments_fingerprint({key: value})}>"
        elif isinstance(value, (int, float, bool)) or value is None:
            safe[key] = value
        elif isinstance(value, dict):
            safe[key] = f"<map:{len(value)} entries>"
        else:
            safe[key] = str(value)[:80]
    return safe
