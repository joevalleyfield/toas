import re
import shlex
from dataclasses import dataclass

import yaml

from ..shell_intent import (
    _retained_lines_with_offsets,
    extract_yaml_blocks,  # noqa: F401 - public re-export for frontier/step tests
    project_loose_command_for_user,
    shell_argv_from_command,
    strip_inert_regions,
)
from ..tools import validate_call
from .executable_fence_lanes import diagnose_executable_fence, parse_fence_plan
from .fence_activation import classify_fence_activation
from .markdown_fence import MarkdownFence, scan_markdown_fences, scan_visible_staged_fences
from .operator_command_parse import split_operator_command
from .plan_recovery_projection import authored_fence_with_context
from .tool_plan_normalization import normalize_tool_plan
from .toolset_fence_lanes import extract_staged_python_toolset_plan, promote_staged_python_toolset
from .xml_tool_call_lanes import (
    extract_malformed_xml_fence_repairs,
    extract_xml_tool_call_plans,
    resolve_xml_fence_repair_plan,
)
from .yaml_healing import extract_yaml_candidate_block

_YAML_PLAN_RE = re.compile(r"```yaml(?: staged)?\s*\n(.*?)\n```", re.DOTALL)


@dataclass(frozen=True)
class PlanSource:
    """Normalized plan plus the authored source span for each operation."""

    plan: list[dict]
    operation_sources: tuple[str, ...]


def _source_operation_spans(
    body: str, parsed: object, plan: list[dict], *, isolate_flow: bool = False
) -> tuple[str, ...] | None:
    end_pos = len(body)
    if (
        isinstance(parsed, dict)
        and "pending_tools" in parsed
        and isinstance(parsed["pending_tools"], list)
    ):
        node = yaml.compose(body)
        if isinstance(node, yaml.MappingNode):
            for k, v in node.value:
                if (
                    isinstance(k, yaml.ScalarNode)
                    and k.value == "pending_tools"
                    and isinstance(v, yaml.SequenceNode)
                ):
                    node = v
                    end_pos = v.end_mark.index
                    break
    elif isinstance(parsed, list):
        node = yaml.compose(body)
    else:
        return (body,)
    if not isinstance(node, yaml.SequenceNode) or len(node.value) != len(plan):
        return None
    if isolate_flow and node.flow_style:
        # The parser's item marks exclude delimiters from the enclosing flow list.
        # Put each item in a block sequence so adjacent recovery spans can be joined.
        sources = tuple(
            "- " + body[item.start_mark.index : item.end_mark.index].replace("\n", "\n  ") + "\n"
            for item in node.value
        )
        # An item can depend on YAML context outside its marks (e.g. an anchor).
        # The caller can render the normalized plan in that case.
        combined = normalize_tool_plan(yaml.safe_load("".join(sources)))[0]
        individual = [normalize_tool_plan(yaml.safe_load(source))[0] for source in sources]
        return sources if combined == plan and individual == [[call] for call in plan] else None
    starts = [body.rfind("\n", 0, item.start_mark.index) + 1 for item in node.value]
    return tuple(body[start:end] for start, end in zip(starts, starts[1:] + [end_pos], strict=True))


def yaml_sources_with_offsets(
    content: str, pattern: re.Pattern[str]
) -> list[tuple[re.Match[str], int]]:
    """Match the inert-filtered view and retain offsets into the authored turn."""
    retained = _retained_lines_with_offsets(content)
    original_line_offsets: dict[int, int] = {}
    cursor = 0
    for line, original_offset in retained:
        original_line_offsets[cursor] = original_offset
        cursor += len(line) + 1
    filtered = "\n".join(line for line, _ in retained)
    sources = []
    for match in pattern.finditer(filtered):
        line_start = filtered.rfind("\n", 0, match.start()) + 1
        sources.append((match, original_line_offsets[line_start] + match.start() - line_start))
    return sources


def extract_plan_source(
    content: str,
    *,
    plan: list[dict],
    staged: bool = False,
    source_position: int | None = None,
    isolate_flow: bool = False,
) -> PlanSource | None:
    """Find *plan* in a YAML fence and retain parser-validated authored spans."""
    for match, offset in yaml_sources_with_offsets(content, _YAML_PLAN_RE):
        if source_position is not None and offset != source_position:
            continue
        is_staged = match[0].startswith("```yaml staged")
        if is_staged != staged:
            continue
        body = match.group(1)
        try:
            parsed = yaml.safe_load(body)
            normalized, error = normalize_tool_plan(parsed)
            if error is not None or normalized != plan:
                continue
            spans = _source_operation_spans(body, parsed, normalized, isolate_flow=isolate_flow)
        except yaml.YAMLError:
            continue
        if spans is not None:
            return PlanSource(plan=normalized, operation_sources=spans)
    if not staged and (source_position is None or source_position == 0):
        try:
            source_view = strip_inert_regions(content)
            parsed = yaml.safe_load(source_view)
            normalized, error = normalize_tool_plan(parsed)
            if error is None and normalized == plan:
                spans = _source_operation_spans(
                    source_view, parsed, normalized, isolate_flow=isolate_flow
                )
                if spans is not None:
                    return PlanSource(plan=normalized, operation_sources=spans)
        except yaml.YAMLError:
            pass
    return None


def render_loose_command_preview(command: str) -> str:
    projected = project_loose_command_for_user(command)
    if "\n" in projected:
        return f"```sh\n{projected}\n```"
    return projected


def render_plan_as_yaml_preview(
    plan: list[dict],
    *,
    verbose: bool = False,
    projection_shape: str = "auto",
) -> str:
    return render_plan_preview(plan, verbose=verbose, projection_shape=projection_shape)


def render_plan_recovery(
    retry: dict,
    remainder: list[dict],
    *,
    retry_source: str | None = None,
    retry_content: str | None = None,
    retry_note: str | None = None,
    remainder_source: str | None = None,
    remainder_reference: str | None = None,
) -> str:
    if retry_content is not None:
        rendered_retry = retry_content.rstrip("\r\n")
    else:
        retry_yaml = (
            retry_source if retry_source is not None else yaml.safe_dump([retry], sort_keys=False)
        ).strip()
        rendered_retry = f"```yaml\n{retry_yaml}\n```"
    sections = [rendered_retry]
    if remainder_reference is not None:
        sections.append(remainder_reference)
    elif remainder:
        remainder_yaml = (
            remainder_source
            if remainder_source is not None
            else yaml.safe_dump(remainder, sort_keys=False)
        ).strip()
        staged_block = (
            remainder_yaml
            if remainder_yaml.startswith("```")
            else f"```yaml staged\n{remainder_yaml}\n```"
        )
        sections.extend(["Remaining forward plan (staged; not yet executable):", staged_block])
    rendered = "\n\n".join(sections)
    if retry_note is not None:
        preview_fence = "`" * (max(map(len, re.findall(r"`+", rendered))) + 1)
        return f"{retry_note}\n\n{preview_fence}text toas-output potency=inert\n{rendered}\n{preview_fence}"
    return f"Retry failed operation (edit directly, then step):\n\n{rendered}"


def render_promoted_staged_plan(frontier_content: str, staged_remainder: list[dict]) -> str:
    """Render a promoted staged remainder in the frontier's fence syntax."""
    promoted_python = promote_staged_python_toolset(frontier_content)
    if promoted_python is not None:
        return promoted_python
    staged_source = extract_plan_source(
        frontier_content, plan=staged_remainder, staged=True, isolate_flow=True
    )
    return (
        f"```yaml\n{''.join(staged_source.operation_sources).strip()}\n```"
        if staged_source is not None
        else render_plan_as_yaml_preview(staged_remainder, projection_shape="yaml")
    )


def extract_staged_plan(content: str) -> list[dict]:
    python_staged = extract_staged_python_toolset_plan(content)
    if python_staged:
        return python_staged
    matches = [
        fence.body.removesuffix("\n")
        for fence in scan_visible_staged_fences(content)
        if fence.info_string == "yaml staged"
    ]
    if len(matches) != 1:
        return []
    try:
        parsed = yaml.safe_load(matches[0])
    except yaml.YAMLError:
        return []
    plan, error = normalize_tool_plan(parsed)
    return plan if error is None and plan is not None else []


def _render_plan_yaml(plan: list[dict]) -> str:
    dumped = yaml.safe_dump(plan, sort_keys=False).strip()
    return f"```yaml\n{dumped}\n```"


def _compact_shell_projection(call: dict) -> str | None:
    if not isinstance(call, dict) or call.keys() - {"tool_name", "args"}:
        return None
    tool_name = call.get("tool_name")
    args = call.get("args")
    if not isinstance(args, dict):
        return None

    if tool_name in {"exec", "shell"} and args.keys() <= {"argv", "command"}:
        argv = args.get("argv")
        if not (
            isinstance(argv, list) and argv and all(isinstance(part, str) and part for part in argv)
        ):
            return None
        if len(argv) == 1 and " " in argv[0]:
            # Preserve original command text for single-token argv forms that
            # already contain spacing/quoting, instead of re-escaping via shlex.
            return project_loose_command_for_user(argv[0].strip())
        if (
            len(argv) >= 3
            and argv[0] in {"sh", "bash"}
            and argv[1] in {"-lc", "-c"}
            and isinstance(argv[2], str)
        ):
            return project_loose_command_for_user(argv[2]) if len(argv) == 3 else None
        return project_loose_command_for_user(shlex.join(argv))

    if tool_name == "shell_script" and args.keys() == {"script"}:
        script = args.get("script")
        if isinstance(script, str) and script.strip():
            normalized = script.strip("\n") if "\n" in script else script.strip()
            if normalized:
                return project_loose_command_for_user(normalized)
    return None


def render_compact_plan_preview(plan: list[dict]) -> str | None:
    if not plan:
        return None
    projections: list[str] = []
    for call in plan:
        projected = _compact_shell_projection(call)
        if projected is None:
            return None
        projections.append(projected)
    return "\n".join(projections)


def render_plan_preview(
    plan: list[dict], *, verbose: bool = False, projection_shape: str = "auto"
) -> str:
    if projection_shape == "yaml":
        return _render_plan_yaml(plan)
    if projection_shape == "shell":
        compact = render_compact_plan_preview(plan)
        return compact if compact is not None else _render_plan_yaml(plan)
    if not verbose:
        compact = render_compact_plan_preview(plan)
        if compact is not None:
            return compact
    return _render_plan_yaml(plan)


def assistant_loose_command_projection(loose_command: str, *, recovered: bool) -> dict:
    projected = project_loose_command_for_user(loose_command)
    if recovered:
        return {
            "role": "user",
            "content": (
                "[WARN] loose command YAML parse failed; using raw "
                "`command:` text as typed.\n\n"
                f"{projected}"
            ),
        }
    return {"role": "user", "content": projected}


def extract_user_shell_argv(command: str) -> list[str] | None:
    if "\n" in command:
        cleaned = command.strip("\n")
        return ["sh", "-lc", cleaned] if cleaned else None
    return shell_argv_from_command(command)


def extract_operator_command(content: str) -> tuple[str, list[str]] | None:
    lines = strip_inert_regions(content).rstrip().splitlines()
    if not lines:
        return None

    last_line = lines[-1].rstrip()
    if not last_line.startswith("/"):
        return None

    try:
        argv = split_operator_command(last_line[1:])
    except ValueError:
        return None

    if not argv:
        return None

    return argv[0], argv[1:]


def extract_operator_commands(content: str) -> list[tuple[str, list[str]]]:
    return [command for command, _ in extract_operator_command_spans(content)]


def extract_operator_command_spans(content: str) -> list[tuple[tuple[str, list[str]], int]]:
    commands: list[tuple[tuple[str, list[str]], int]] = []
    fences = scan_markdown_fences(content)
    for raw, offset in _retained_lines_with_offsets(content):
        line = raw.rstrip()
        if not line.startswith("/") or any(
            fence.opening_offset < offset < fence.closing_offset for fence in fences
        ):
            continue
        try:
            argv = split_operator_command(line[1:])
        except ValueError:
            continue
        if not argv:
            continue
        commands.append(((argv[0], argv[1:]), offset))
    return commands


def _build_tool_plan_candidate(
    tool_plan: list[dict], *, projection_shape: str
) -> tuple[dict | None, str | None]:
    for item in tool_plan:
        try:
            validate_call(item)
        except RuntimeError as exc:
            return None, str(exc)
    verbose_preview = _render_plan_yaml(tool_plan)
    if projection_shape in {"json", "python", "mixed", "diff"}:
        from .staged_call_views import format_view_warnings, render_plan_view

        rendered = render_plan_view(tool_plan, view=projection_shape)
        preview = (
            f"{format_view_warnings(rendered.warnings)}\n\n{rendered.text}"
            if rendered.warnings
            else rendered.text
        )
    else:
        preview = render_plan_preview(tool_plan, projection_shape=projection_shape)
    return {
        "kind": "tool_plan",
        "preview": preview,
        "adopt": preview,
        "preview_verbose": verbose_preview,
        "adopt_verbose": verbose_preview,
    }, None


def _build_xml_fence_repair_candidate(
    repair, *, projection_shape: str
) -> tuple[dict | None, str | None]:
    tool_plan, error = resolve_xml_fence_repair_plan(repair)
    if error is not None:
        return None, error
    if tool_plan is None:
        return {
            "kind": "tool_plan",
            "preview": repair.fence_text,
            "adopt": repair.fence_text,
            "preview_verbose": repair.fence_text,
            "adopt_verbose": repair.fence_text,
        }, None
    candidate, invalid = _build_tool_plan_candidate(tool_plan, projection_shape=projection_shape)
    if invalid is not None or candidate is None:
        return None, f"xml. invalid tool plan item: {invalid}"
    if projection_shape == "auto":
        candidate = {**candidate, "preview": repair.fence_text, "adopt": repair.fence_text}
    return candidate, None


def _collect_fence_candidates(
    content: str,
    *,
    fences: list[MarkdownFence],
    indexed: list[tuple[int, int, dict]],
    skipped: list[str],
    projection_shape: str,
) -> None:
    for fence in fences:
        activation = classify_fence_activation(fence)
        if activation.status == "inert":
            continue
        if activation.status == "unsupported":
            skipped.append(f"{activation.language or 'fence'}. {activation.reason}")
            continue
        if diag := diagnose_executable_fence(fence, activation, content=content):
            skipped.append(f"{activation.language or 'fence'}. {diag}")
            continue
        plan = parse_fence_plan(fence, content=content, activation=activation)
        if plan is None:
            continue
        candidate, invalid = _build_tool_plan_candidate(plan, projection_shape=projection_shape)
        if invalid is not None or candidate is None:
            skipped.append(f"{activation.language or 'fence'}. invalid tool plan item: {invalid}")
            continue
        if projection_shape == "auto":
            authored = authored_fence_with_context(
                fence, activation, content=content, fences=fences
            )
            candidate.update(
                preview=authored, adopt=authored, preview_verbose=authored, adopt_verbose=authored
            )
        indexed.append((fence.opening_offset, len(indexed), candidate))


def _collect_xml_candidates(
    content: str,
    *,
    indexed: list[tuple[int, int, dict]],
    skipped: list[str],
    projection_shape: str,
) -> None:
    for plan, offset in extract_xml_tool_call_plans(content):
        candidate, invalid = _build_tool_plan_candidate(plan, projection_shape=projection_shape)
        if invalid is not None or candidate is None:
            skipped.append(f"xml. invalid tool plan item: {invalid}")
        else:
            indexed.append((offset, len(indexed), candidate))
    for repair in extract_malformed_xml_fence_repairs(content):
        candidate, error = _build_xml_fence_repair_candidate(
            repair, projection_shape=projection_shape
        )
        if error is not None or candidate is None:
            assert error is not None
            skipped.append(error)
        else:
            indexed.append((repair.start, len(indexed), candidate))


def extract_frontier_assistant_candidates(
    content: str, *, projection_shape: str = "auto"
) -> tuple[list[dict], list[str]]:
    fences = scan_markdown_fences(content)
    indexed: list[tuple[int, int, dict]] = []
    skipped: list[str] = []
    yaml_index = 0
    for match, offset in yaml_sources_with_offsets(content, _YAML_PLAN_RE):
        if match[0].startswith("```yaml staged"):
            continue
        opening_offset = content.rfind("\n", 0, offset) + 1
        matching_fence = next(
            (fence for fence in fences if fence.opening_offset == opening_offset), None
        )
        if (
            matching_fence is not None
            and (act := classify_fence_activation(matching_fence)).language == "yaml"
            and act.status != "inert"
        ):
            continue
        yaml_index += 1
        candidate, skip = extract_yaml_candidate_block(
            match.group(1),
            yaml_index,
            normalize_fn=normalize_tool_plan,
            validate_fn=validate_call,
            build_candidate_fn=lambda tp: _build_tool_plan_candidate(
                tp, projection_shape=projection_shape
            ),
            loose_candidate_fn=lambda cmd: {
                "kind": "assistant_loose_command",
                "preview": render_loose_command_preview(cmd),
                "adopt": project_loose_command_for_user(cmd),
            },
        )
        if skip is not None:
            skipped.append(skip)
        elif candidate is not None:
            indexed.append((offset, len(indexed), candidate))
    _collect_fence_candidates(
        content, fences=fences, indexed=indexed, skipped=skipped, projection_shape=projection_shape
    )
    _collect_xml_candidates(
        content, indexed=indexed, skipped=skipped, projection_shape=projection_shape
    )
    indexed.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in indexed], skipped
