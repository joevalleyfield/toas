import re
import shlex
from dataclasses import dataclass

import yaml

from ..shell_intent import (
    _retained_lines_with_offsets,
    extract_yaml_blocks,
    project_loose_command_for_user,
    shell_argv_from_command,
    strip_inert_regions,
)
from ..tools import validate_call
from .executable_fence_lanes import parse_json_exec_fence
from .markdown_fence import scan_markdown_fences
from .operator_command_parse import split_operator_command
from .tool_plan_normalization import normalize_tool_plan
from .toolset_fence_lanes import (
    extract_staged_python_toolset_plan,
    has_python_toolset_fence,
    render_python_toolset_calls,
)
from .xml_tool_call_lanes import (
    extract_malformed_xml_fence_repairs,
    extract_xml_tool_call_plans,
    resolve_xml_fence_repair_plan,
)
from .yaml_healing import heal_candidate_yaml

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
    if isinstance(parsed, dict) and "pending_tools" in parsed and isinstance(parsed["pending_tools"], list):
        node = yaml.compose(body)
        if isinstance(node, yaml.MappingNode):
            for k, v in node.value:
                if isinstance(k, yaml.ScalarNode) and k.value == "pending_tools" and isinstance(v, yaml.SequenceNode):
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
            "- " + body[item.start_mark.index:item.end_mark.index].replace("\n", "\n  ") + "\n"
            for item in node.value
        )
        # An item can depend on YAML context outside its marks (e.g. an anchor).
        # The caller can render the normalized plan in that case.
        combined = normalize_tool_plan(yaml.safe_load("".join(sources)))[0]
        individual = [normalize_tool_plan(yaml.safe_load(source))[0] for source in sources]
        return sources if combined == plan and individual == [[call] for call in plan] else None
    starts = [body.rfind("\n", 0, item.start_mark.index) + 1 for item in node.value]
    return tuple(body[start:end] for start, end in zip(starts, starts[1:] + [end_pos], strict=True))


def yaml_sources_with_offsets(content: str, pattern: re.Pattern[str]) -> list[tuple[re.Match[str], int]]:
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
                spans = _source_operation_spans(source_view, parsed, normalized, isolate_flow=isolate_flow)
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
        retry_yaml = (retry_source if retry_source is not None else yaml.safe_dump([retry], sort_keys=False)).strip()
        rendered_retry = f"```yaml\n{retry_yaml}\n```"
    sections = [rendered_retry]
    if remainder_reference is not None:
        sections.extend(["Remaining referenced assistant source (bounded):", remainder_reference])
    elif remainder:
        remainder_yaml = (
            remainder_source if remainder_source is not None else yaml.safe_dump(remainder, sort_keys=False)
        ).strip()
        staged_block = remainder_yaml if remainder_yaml.startswith("```") else f"```yaml staged\n{remainder_yaml}\n```"
        sections.extend(["Remaining forward plan (staged; not yet executable):", staged_block])
    rendered = "\n\n".join(sections)
    if retry_note is not None:
        preview_fence = "`" * (max(map(len, re.findall(r"`+", rendered))) + 1)
        return f"{retry_note}\n\n{preview_fence}text toas-output potency=inert\n{rendered}\n{preview_fence}"
    return f"Retry failed operation (edit directly, then step):\n\n{rendered}"


def render_promoted_staged_plan(frontier_content: str, staged_remainder: list[dict]) -> str:
    """Render a promoted staged remainder in the frontier's fence syntax."""
    if has_python_toolset_fence(frontier_content):
        return render_python_toolset_calls(staged_remainder, staged=False)
    staged_source = extract_plan_source(frontier_content, plan=staged_remainder, staged=True, isolate_flow=True)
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
        for fence in scan_markdown_fences(content)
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
    if not isinstance(call, dict):
        return None
    tool_name = call.get("tool_name")
    args = call.get("args")
    if not isinstance(args, dict):
        return None

    if tool_name in {"exec", "shell"}:
        argv = args.get("argv")
        if not (isinstance(argv, list) and argv and all(isinstance(part, str) and part for part in argv)):
            return None
        if len(argv) == 1 and " " in argv[0]:
            # Preserve original command text for single-token argv forms that
            # already contain spacing/quoting, instead of re-escaping via shlex.
            return project_loose_command_for_user(argv[0].strip())
        if len(argv) >= 3 and argv[0] in {"sh", "bash"} and argv[1] in {"-lc", "-c"} and isinstance(argv[2], str):
            return project_loose_command_for_user(argv[2])
        return project_loose_command_for_user(shlex.join(argv))

    if tool_name == "shell_script":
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


def render_plan_preview(plan: list[dict], *, verbose: bool = False, projection_shape: str = "auto") -> str:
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
        if not line.startswith("/") or any(fence.opening_offset < offset < fence.closing_offset for fence in fences):
            continue
        try:
            argv = split_operator_command(line[1:])
        except ValueError:
            continue
        if not argv:
            continue
        commands.append(((argv[0], argv[1:]), offset))
    return commands


def _build_tool_plan_candidate(tool_plan: list[dict], *, projection_shape: str) -> tuple[dict | None, str | None]:
    for item in tool_plan:
        try:
            validate_call(item)
        except RuntimeError as exc:
            return None, str(exc)
    verbose_preview = _render_plan_yaml(tool_plan)
    preview = render_plan_preview(tool_plan, projection_shape=projection_shape)
    return {
        "kind": "tool_plan",
        "preview": preview,
        "adopt": preview,
        "preview_verbose": verbose_preview,
        "adopt_verbose": verbose_preview,
    }, None


def _build_xml_fence_repair_candidate(repair, *, projection_shape: str) -> tuple[dict | None, str | None]:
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


def _append_explicit_assistant_candidates(
    content: str, *, candidates: list[dict], skipped: list[str], projection_shape: str
) -> None:
    indexed: list[tuple[int, dict]] = []
    plans: list[tuple[list[dict], int, str, str | None]] = [(plan, offset, "xml", None) for plan, offset in extract_xml_tool_call_plans(content)]
    plans.extend(
        (plan, fence.opening_offset, "json", content[fence.opening_offset:fence.closing_line_end].rstrip())
        for fence in scan_markdown_fences(content) if (plan := parse_json_exec_fence(fence)) is not None
    )
    for tool_plan, offset, language, authored in plans:
        candidate, invalid = _build_tool_plan_candidate(tool_plan, projection_shape=projection_shape)
        if invalid is not None or candidate is None:
            skipped.append(f"{language}. invalid tool plan item: {invalid}")
        else:
            if authored is not None and projection_shape == "auto":
                candidate.update(preview=authored, adopt=authored, preview_verbose=authored, adopt_verbose=authored)
            indexed.append((offset, candidate))
    for repair in extract_malformed_xml_fence_repairs(content):
        candidate, error = _build_xml_fence_repair_candidate(repair, projection_shape=projection_shape)
        if error is not None or candidate is None:
            assert error is not None
            skipped.append(error)
        else:
            indexed.append((repair.start, candidate))
    indexed.sort(key=lambda item: item[0])
    candidates.extend(candidate for _, candidate in indexed)


def extract_frontier_assistant_candidates(content: str, *, projection_shape: str = "auto") -> tuple[list[dict], list[str]]:
    candidates: list[dict] = []
    skipped: list[str] = []
    for i, block in enumerate(extract_yaml_blocks(content), start=1):
        looks_callable = any(
            token in block
            for token in ("tool_name:", "operation:", "name:", "tool:", "command:", "cmd:")
        )
        parsed = None
        parse_exc = None
        try:
            parsed = yaml.safe_load(block)
        except yaml.YAMLError as exc:
            parse_exc = exc

        has_valid_plan = False
        if parsed is not None:
            if isinstance(parsed, dict) and any(parsed.get(k) for k in ("command", "cmd")):
                has_valid_plan = True
            else:
                tool_plan_check, tool_plan_err = normalize_tool_plan(parsed)
                if tool_plan_check is not None and tool_plan_err is None:
                    try:
                        for item in tool_plan_check:
                            validate_call(item)
                        has_valid_plan = True
                    except RuntimeError:
                        has_valid_plan = False

        if not has_valid_plan and looks_callable:
            healed = heal_candidate_yaml(block)
            if healed is not None:
                healed_parsed = yaml.safe_load(healed)
                healed_plan, healed_err = normalize_tool_plan(healed_parsed)
                if healed_plan is not None and healed_err is None:
                    try:
                        for item in healed_plan:
                            validate_call(item)
                        parsed = healed_parsed
                        parse_exc = None
                    except RuntimeError:
                        pass

        if parsed is None and parse_exc is not None:
            if looks_callable:
                problem = "yaml parse error"
                mark = getattr(parse_exc, "problem_mark", None)
                if mark is not None:
                    problem += f" at line {mark.line + 1}, column {mark.column + 1}"
                lines = [line.strip() for line in block.splitlines() if line.strip()]
                if lines:
                    snippet = lines[0]
                    if len(snippet) > 60:
                        snippet = snippet[:57] + "..."
                    problem += f" near `{snippet}`"
                # Help users recover from near-miss callable YAML without silently accepting bad syntax.
                if "argv:" in block:
                    problem += (
                        ' (hint: under `arguments`, use `argv: ["pwd"]` or indent a YAML list below `argv:`)'
                    )
                skipped.append(f"{i}. {problem}")
            continue
        if isinstance(parsed, dict):
            command = parsed.get("command")
            if not isinstance(command, str):
                command = parsed.get("cmd")
            if isinstance(command, str) and command.strip():
                cleaned = command.strip("\n") if "\n" in command else command.strip()
                if cleaned:
                    candidates.append(
                        {
                            "kind": "assistant_loose_command",
                            "preview": render_loose_command_preview(cleaned),
                            "adopt": project_loose_command_for_user(cleaned),
                        }
                    )
                continue
        tool_plan, tool_plan_error = normalize_tool_plan(parsed)
        if tool_plan is not None:
            candidate, invalid = _build_tool_plan_candidate(tool_plan, projection_shape=projection_shape)
            if invalid is not None or candidate is None:
                skipped.append(f"{i}. invalid tool plan item: {invalid}")
                continue
            candidates.append(candidate)
            continue
        if looks_callable and tool_plan_error in {
            "conflicting callable keys: tool_name and operation",
            "conflicting callable keys: tool_name, operation, name, tool",
            "conflicting argument keys: args, arguments, params",
            "conflicting argument keys: args, arguments, params, parameters",
            "arguments must be a mapping",
            "conflicting intent keys: intent and intention",
            "intent must be a string",
            "conflicting shell payload keys: argv with command/cmd",
            "invalid shell command: command/cmd must be a non-empty string",
        }:
            skipped.append(f"{i}. invalid callable block: {tool_plan_error}")
            continue
        if looks_callable:
            skipped.append(f"{i}. callable-looking YAML block did not match supported shapes")
    _append_explicit_assistant_candidates(content, candidates=candidates, skipped=skipped, projection_shape=projection_shape)
    return candidates, skipped
