"""Lossless source-form adapters for retry materialization."""

from __future__ import annotations

from dataclasses import dataclass

import yaml

from ..yaml_loader import safe_load_yaml
from .fence_activation import body_marker_timeout_target, classify_fence_activation
from .markdown_fence import fence_attributes, scan_markdown_fences
from .tool_plan_normalization import normalize_tool_plan


@dataclass(frozen=True)
class RetryMaterialization:
    """A source-preserving retry projection or an explicit refusal."""

    content: str | None
    reason: str | None = None


def materialize_yaml_timeout(*, content: str, call: dict, timeout_s: int) -> RetryMaterialization:
    """Patch the operation's actual args mapping and check the executed shape."""
    refusal = RetryMaterialization(
        None, "YAML args cannot be patched without changing the authored operation"
    )
    try:
        operation = yaml.compose(content, Loader=yaml.SafeLoader)
        if isinstance(operation, yaml.SequenceNode) and len(operation.value) == 1:
            operation = operation.value[0]
        if not isinstance(operation, yaml.MappingNode):
            return refusal
        args_entries = [
            (key, value)
            for key, value in operation.value
            if key.value in ("args", "arguments", "params", "parameters")
        ]
        if not args_entries:
            key = operation.value[0][0]
            start = key.start_mark.index
            if operation.flow_style:
                insertion = f"args: {{timeout_s: {timeout_s}}}, "
            else:
                indent = " " * key.start_mark.column
                insertion = f"args:\n{indent}  timeout_s: {timeout_s}\n{indent}"
        else:
            if len(args_entries) != 1:
                return refusal
            key, args = args_entries[0]
            if not isinstance(args, yaml.MappingNode) or args.start_mark.index < key.end_mark.index:
                return refusal
            timeouts = [name for name, _ in args.value if name.value == "timeout_s"]
            if len(timeouts) > 1:
                return refusal
            if "timeout_s" in call["args"]:
                return (
                    RetryMaterialization(content)
                    if normalize_tool_plan(safe_load_yaml(content))[0] == [call]
                    else refusal
                )
            if args.flow_style:
                start = args.end_mark.index - 1
                insertion = f"timeout_s: {timeout_s}"
                if args.value:
                    start = args.value[0][0].start_mark.index
                    insertion += ", "
            else:
                first_key = args.value[0][0]
                start = first_key.start_mark.index
                insertion = f"timeout_s: {timeout_s}\n" + " " * first_key.start_mark.column

        patched = content[:start] + insertion + content[start:]
        plan, error = normalize_tool_plan(safe_load_yaml(patched))
        expected = {**call, "args": {**call["args"], "timeout_s": timeout_s}}
        if error is None and plan == [expected]:
            return RetryMaterialization(patched)
    except yaml.YAMLError:
        pass
    return refusal


def materialize_executable_fence_timeout(
    *, content: str, opening_offset: int, timeout_s: int
) -> RetryMaterialization:
    """Patch one active executable fence header without touching its body."""
    if not isinstance(timeout_s, int) or timeout_s <= 0:
        return RetryMaterialization(None, "timeout must be a positive integer")
    fence = next(
        (item for item in scan_markdown_fences(content) if item.opening_offset == opening_offset),
        None,
    )
    if fence is None:
        return RetryMaterialization(None, "source fence is unavailable")
    activation = classify_fence_activation(fence)
    if activation.status != "active":
        return RetryMaterialization(None, "source fence is not executable")
    if activation.language in {"json", "yaml"}:
        return RetryMaterialization(None, "source fence has no header timeout contract")
    target = body_marker_timeout_target(fence)
    if target is not None:
        insert_offset, attributes = target
    else:
        insert_offset, attributes = fence.opening_line_end, fence_attributes(fence)
    if attributes is None:
        return RetryMaterialization(None, "source fence attributes are malformed")
    matching = [attribute for attribute in attributes if attribute.name == "timeout_s"]
    if len(matching) > 1:
        return RetryMaterialization(None, "source fence repeats timeout_s")
    if matching:
        attribute = matching[0]
        patched = content[: attribute.value_start] + str(timeout_s) + content[attribute.value_end :]
    else:
        patched = content[:insert_offset] + f" timeout_s={timeout_s}" + content[insert_offset:]
    patched_fence = next(
        (item for item in scan_markdown_fences(patched) if item.opening_offset == opening_offset),
        None,
    )
    if patched_fence is None or classify_fence_activation(patched_fence).status != "active":
        return RetryMaterialization(None, "patched fence is not executable")
    return RetryMaterialization(patched)
