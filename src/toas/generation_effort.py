"""Data definitions and loading for model-specific reasoning effort mappings."""

import re
from dataclasses import dataclass, field

EFFORT_VALUES = ("unset", "low", "medium", "high", "xhigh", "off")
DIALECT_ONLY_EFFORT_VALUES = ("xhigh", "off")

# Model identity, transport, and native tools belong to the invocation contract.
_RESERVED_FIELDS = frozenset(
    {
        "model",
        "messages",
        "input",
        "prompt",
        "stream",
        "stream_options",
        "max_tokens",
        "max_completion_tokens",
        "tools",
        "tool_choice",
        "parallel_tool_calls",
        "toolConfig",
        "id_slot",
        "cache_prompt",
    }
)


@dataclass(frozen=True)
class EffortMapping:
    path: str
    values: dict[str, str | int | bool] = field(default_factory=dict)


EffortMappings = dict[str, dict[str, EffortMapping]]


def _mapping(value: object, scope: str) -> EffortMapping:
    if not isinstance(value, dict) or value.keys() - {"path", "values"}:
        raise ValueError(f"{scope}: expected a table with path and optional values")
    path = value.get("path")
    if not isinstance(path, str) or (
        path
        and (
            not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z_][A-Za-z0-9_-]*)*", path)
            or path.split(".", 1)[0] in _RESERVED_FIELDS
        )
    ):
        raise ValueError(
            f"{scope}.path: expected a provider field path or an empty string to suppress"
        )
    values = value.get("values", {})
    if not isinstance(values, dict) or bool(values) != bool(path):
        raise ValueError(f"{scope}.values: specify values for a wire path only")
    for effort, literal in values.items():
        if effort not in EFFORT_VALUES[1:] or not isinstance(literal, (str, int)):
            raise ValueError(
                f"{scope}.values.{effort}: expected a supported logical effort and a string, integer, or boolean"
            )
    return EffortMapping(path, values)


def merge_effort_mappings(base: EffortMappings, value: object) -> EffortMappings:
    if not isinstance(value, dict):
        raise ValueError("llm.effort_mappings: expected a table keyed by endpoint and model")
    result = dict(base)
    for endpoint, models in value.items():
        if not isinstance(models, dict):
            raise ValueError(f"llm.effort_mappings.{endpoint}: expected a table keyed by model")
        incoming = {
            model: _mapping(item, f"llm.effort_mappings.{endpoint}.{model}")
            for model, item in models.items()
        }
        result[endpoint] = {**result.get(endpoint, {}), **incoming}
    return result
