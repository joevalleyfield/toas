"""Inert plan-level context around normalized tool requests."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..tools_cluster.registry import SPILL_CONTROLS

_FENCE_OUTPUT_CONTROLS = ("out", "err", "append_out", "append_err")


def normalize_warnings(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(item.strip() for item in raw if isinstance(item, str) and item.strip())


def attach_call_warnings(result: dict[str, Any], warnings: object) -> dict[str, Any]:
    cleaned = normalize_warnings(warnings)
    if cleaned:
        existing = list(normalize_warnings(result.get("warnings")))
        existing.extend(cleaned)
        result["warnings"] = existing
    return result


@dataclass(frozen=True)
class ToolRequest:
    """One normalized capability request offered to the execution path."""

    capability: str
    arguments: dict[str, Any]
    stated_intention: str | None = None
    warnings: tuple[str, ...] = ()
    controls: dict[str, Any] = field(default_factory=dict)
    toolset: str | None = None

    def as_dict(self) -> dict[str, Any]:
        request: dict[str, Any] = {"tool_name": self.capability, "args": dict(self.arguments)}
        if self.stated_intention is not None:
            request["intention"] = self.stated_intention
        if self.warnings:
            request["warnings"] = list(self.warnings)
        if self.toolset is not None and self.toolset != "toas":
            request["toolset"] = self.toolset
        for key, value in self.controls.items():
            request[key] = value
        return request


@dataclass(frozen=True)
class ActionPlan:
    """One recognized plan and its plan-level provenance context."""

    requests: tuple[ToolRequest, ...]
    origin: str | None = None
    ingress: str | None = None
    source: str | None = None
    plan_position: int | None = None
    selection_id: str | None = None
    toolset: str | None = None
    language_fence: bool = False

    @classmethod
    def from_normalized_plan(
        cls,
        plan: list[dict],
        *,
        origin: str | None = None,
        ingress: str | None = None,
        source: str | None = None,
        plan_position: int | None = None,
        selection_id: str | None = None,
        toolset: str | None = None,
        language_fence: bool = False,
    ) -> ActionPlan:
        controls = (
            (*SPILL_CONTROLS, "continue_on_error", *_FENCE_OUTPUT_CONTROLS)
            if language_fence
            else (*SPILL_CONTROLS, "continue_on_error")
        )
        requests = tuple(
            ToolRequest(
                capability=str(request["tool_name"]),
                arguments=dict(request.get("args", {})),
                stated_intention=request.get("intention"),
                warnings=normalize_warnings(request.get("warnings")),
                controls={key: request[key] for key in controls if request.get(key) is not None},
                toolset=request.get("toolset") or toolset,
            )
            for request in plan
        )
        return cls(
            requests=requests,
            origin=origin,
            ingress=ingress,
            source=source,
            plan_position=plan_position,
            selection_id=selection_id,
            toolset=toolset,
            language_fence=language_fence,
        )

    def as_normalized_plan(self) -> list[dict[str, Any]]:
        """Return the incumbent list shape for existing execution/storage code."""
        return [request.as_dict() for request in self.requests]
