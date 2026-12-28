"""Heal malformed YAML tool call candidates (indentation and outdent recovery)."""

from __future__ import annotations

import re

import yaml
from yaml.scanner import ScannerError
from yaml.tokens import (
    BlockEntryToken,
    FlowMappingEndToken,
    FlowMappingStartToken,
    FlowSequenceEndToken,
    FlowSequenceStartToken,
    Token,
    ValueToken,
)

from ..yaml_loader import safe_load_yaml

OPERATION_RE = re.compile(r"^(\s*)-\s+(operation|tool_name|name|tool):")
ARGS_RE = re.compile(r"^(\s*)(arguments|args|params|intent|intention):")
SUBKEY_RE = re.compile(
    r"^(\s*)(path|search_block|replacement_block|start_line|end_line|match_mode|"
    r"expected_count|search_indent|replacement_indent|ensure_trailing_newline|"
    r"content|force|append|patch|argv|cwd|timeout_s|env|script):"
)

SCALAR_KEYS = frozenset({"search_block", "replacement_block", "content", "patch"})
DELIM_RE = re.compile(
    r"^\s*(search_block|replacement_block|content|force|append|patch|path|start_line|end_line|match_mode|"
    r"expected_count|search_indent|replacement_indent|ensure_trailing_newline|intent|intention|"
    r"operation|tool_name|name|tool|arguments|args|params|parameters|argv|cwd|timeout_s|env|script|"
    r"-\s+(operation|tool_name|name|tool))\s*:"
)
_BLOCK_SCALAR_HEADER_RE = re.compile(
    r"^(?P<style>[|>])(?P<chomp>[+-])?(?:[1-9](?P<chomp_after>[+-])?)?(?:\s*(?:#.*)?)?$"
)


def _parse_block_scalar_header(rest: str) -> tuple[str, str] | None:
    if not rest:
        return "|", ""
    match = _BLOCK_SCALAR_HEADER_RE.match(rest)
    if not match:
        return None
    return match.group("style"), match.group("chomp") or match.group("chomp_after") or ""


# Matches an unquoted intent/intention scalar value containing a mid-value ": "
# (colon + space) — the lightweight-model phrase-colon misfire that breaks parsing.
# A trailing colon (value ending in ":") is intentionally NOT matched.
_INTENT_MID_COLON_RE = re.compile(r"^(?P<indent>[ \t]*)(?P<key>intent|intention): (?P<value>.+)$")


def _requote_mid_colon_intent(block: str) -> str | None:
    lines = block.split("\n")
    for i, line in enumerate(lines):
        m = _INTENT_MID_COLON_RE.match(line)
        if not m:
            continue
        value = m.group("value")
        if value.startswith(('"', "'")):
            continue
        if value.endswith(":"):
            continue
        if ": " not in value:
            continue
        quoted = value.replace('"', '\\"')
        lines[i] = f'{m.group("indent")}{m.group("key")}: "{quoted}"'
        return "\n".join(lines)
    return None


def heal_candidate_yaml(block: str) -> str | None:
    """Attempt to heal malformed candidate YAML block containing tool operations."""
    if not isinstance(block, str) or not block.strip():
        return None

    lines = block.splitlines()

    # Step 1: Normalize key nesting and alignment
    normalized_lines: list[str] = []
    in_list = False
    list_indent = 0
    in_args = False
    args_indent = 0

    for line in lines:
        stripped = line.strip()
        leading = len(line) - len(line.lstrip())

        op_match = OPERATION_RE.match(line)
        args_match = ARGS_RE.match(line)
        subkey_match = SUBKEY_RE.match(line)

        if op_match:
            in_list = True
            list_indent = len(op_match.group(1))
            in_args = False
            normalized_lines.append(line)
        elif in_list and args_match and leading <= list_indent:
            in_args = True
            args_indent = list_indent + 2
            normalized_lines.append(" " * args_indent + stripped)
        elif in_list and in_args and subkey_match and leading <= args_indent:
            normalized_lines.append(" " * (args_indent + 2) + stripped)
        elif not in_list and args_match:
            in_args = True
            args_indent = leading
            normalized_lines.append(line)
        elif not in_list and in_args and subkey_match and leading <= args_indent:
            normalized_lines.append(" " * (args_indent + 2) + stripped)
        else:
            normalized_lines.append(line)

    # Step 2: Normalize block scalars (search_block, replacement_block, content, patch)
    healed_lines: list[str] = []
    i = 0
    n = len(normalized_lines)
    while i < n:
        line = normalized_lines[i]
        key_match = re.match(r"^(\s*)([a-zA-Z0-9_]+)\s*:(.*)$", line)
        if key_match and key_match.group(2) in SCALAR_KEYS:
            header = _parse_block_scalar_header(key_match.group(3).strip())
            if header is None:
                healed_lines.append(line)
                i += 1
                continue
            key_indent_str = key_match.group(1)
            key_indent = len(key_indent_str)
            key = key_match.group(2)
            style, chomp = header

            body_lines: list[str] = []
            i += 1
            while i < n:
                curr = normalized_lines[i]
                curr_leading = len(curr) - len(curr.lstrip())
                if curr_leading <= key_indent and DELIM_RE.match(curr):
                    break
                body_lines.append(curr)
                i += 1

            non_blank_indents = [len(l) - len(l.lstrip()) for l in body_lines if l.strip()]
            if non_blank_indents:
                m = min(non_blank_indents)
                req_b = key_indent + 2
                delta = req_b - m
                shifted_body: list[str] = []
                for l in body_lines:
                    if l.strip():
                        new_indent = len(l) - len(l.lstrip()) + delta
                        shifted_body.append(" " * new_indent + l.lstrip())
                    else:
                        shifted_body.append("")
                healed_lines.append(f"{key_indent_str}{key}: {style}2{chomp}")
                healed_lines.extend(shifted_body)
            else:
                healed_lines.append(f"{key_indent_str}{key}: {style}{chomp}")
                healed_lines.extend(body_lines)
        else:
            healed_lines.append(line)
            i += 1

    healed = "\n".join(healed_lines)
    if block.endswith("\n"):
        healed += "\n"
    try:
        safe_load_yaml(healed)
        return healed
    except yaml.YAMLError:
        re_quoted = _requote_mid_colon_intent(healed)
        if re_quoted is None:
            return None
        try:
            safe_load_yaml(re_quoted)
            return re_quoted
        except yaml.YAMLError:
            return None


_YAML_FENCE_RE = re.compile(
    r"(?P<open>^[ \t]*(?P<fence>```+)yaml(?:[ \t]+staged)?[ \t]*\r?\n)(?P<body>.*?)(?P<close>\r?\n[ \t]*(?P=fence)[ \t]*$)",
    re.DOTALL | re.MULTILINE,
)

CALLABLE_TOKENS = (
    "tool_name:",
    "operation:",
    "name:",
    "tool:",
    "command:",
    "cmd:",
    "arguments:",
    "args:",
    "params:",
    "parameters:",
    "intent:",
    "intention:",
    "search_block:",
    "replacement_block:",
)


def _is_callable_block(text: str) -> bool:
    return any(token in text for token in CALLABLE_TOKENS)


def _validate_healed_yaml(healed: str) -> bool:
    from .tool_plan_normalization import normalize_tool_plan

    parsed = safe_load_yaml(healed)
    plan, err = normalize_tool_plan(parsed)
    return plan is not None and err is None


def _is_valid_callable_yaml(text: str) -> bool:
    try:
        return _validate_healed_yaml(text)
    except yaml.YAMLError:
        return False


def _heal_callable_block(body: str) -> str | None:
    if not _is_callable_block(body) or _is_valid_callable_yaml(body):
        return None
    healed = heal_candidate_yaml(body)
    if healed is None or healed == body or not _validate_healed_yaml(healed):
        return None
    return healed


def heal_assistant_completion(content: str) -> str:
    """Heal malformed YAML code blocks inside an assistant completion."""
    if not isinstance(content, str) or not content:
        return content

    def _replace_match(match: re.Match[str]) -> str:
        healed = _heal_callable_block(match.group("body"))
        return (
            match.group(0)
            if healed is None
            else f"{match.group('open')}{healed}{match.group('close')}"
        )

    healed_content, count = _YAML_FENCE_RE.subn(_replace_match, content)
    if count > 0:
        return healed_content

    # If no fences were present, check if the raw content itself is an unfenced tool call block
    healed = _heal_callable_block(content)
    return content if healed is None else healed


def load_state_seed_yaml(block: str) -> object:
    """Load a generated state seed, allowing reserved indicators in block values."""
    try:
        return safe_load_yaml(block)
    except ScannerError as original:
        candidate = _quote_state_seed_value(block, original)
        while candidate is not None:
            try:
                return safe_load_yaml(candidate)
            except ScannerError as exc:
                candidate = _quote_state_seed_value(candidate, exc)
            except yaml.YAMLError:
                break
        raise


def _quote_state_seed_value(block: str, error: ScannerError) -> str | None:
    mark = error.problem_mark
    if mark is None or block[mark.index : mark.index + 1] not in {"`", "@"}:
        return None

    # Use the scanner to confirm that the bad token starts a same-line block
    # value. Earlier lines may contain quotes, literal text, or flow YAML.
    previous: Token | None = None
    flow_depth = 0
    try:
        for token in yaml.scan(block, Loader=yaml.SafeLoader):
            if isinstance(token, (FlowMappingStartToken, FlowSequenceStartToken)):
                flow_depth += 1
            elif isinstance(token, (FlowMappingEndToken, FlowSequenceEndToken)):
                flow_depth -= 1
            previous = token
    except ScannerError:
        pass

    if flow_depth or not isinstance(previous, (BlockEntryToken, ValueToken)):
        return None
    separator = previous.end_mark
    if separator.line != mark.line or block[separator.index : mark.index].strip(" \t"):
        return None

    line = block[mark.index :].splitlines()[0]
    # A whitespace-prefixed comment and trailing whitespace remain outside
    # the quoted value, as with a normal YAML plain scalar.
    value = re.split(r"[ \t]+#", line, maxsplit=1)[0].rstrip(" \t")
    quoted = "'" + value.replace("'", "''") + "'"
    return block[: mark.index] + quoted + block[mark.index + len(value) :]


def format_yaml_error(
    exc: yaml.YAMLError,
    source_text: str | None = None,
    *,
    label: str = "YAML",
) -> str:
    """Format a PyYAML error into a single-line diagnostic with location and offending line."""
    problem = getattr(exc, "problem", None)
    context = getattr(exc, "context", None)
    parts = [p for p in (problem, context) if isinstance(p, str) and p]
    if len(parts) == 2:
        detail = f"{parts[0]} ({parts[1]})"
    elif parts:
        detail = parts[0]
    else:
        detail = str(exc).splitlines()[0] if str(exc) else "parse error"

    mark = getattr(exc, "problem_mark", None)
    if mark is None:
        return f"invalid {label}: {detail}"

    line_no = int(mark.line) + 1
    col_no = int(mark.column) + 1
    location = f"line {line_no}, col {col_no}"
    if isinstance(source_text, str):
        lines = source_text.splitlines()
        if 0 <= mark.line < len(lines):
            snippet = lines[mark.line].strip()
            if len(snippet) > 120:
                snippet = snippet[:117] + "..."
            if snippet:
                location += f"; line_text={snippet!r}"
    return f"invalid {label}: {detail} ({location})"


_CALLABLE_SHAPE_ERRORS = frozenset(
    {
        "conflicting callable keys: tool_name and operation",
        "conflicting callable keys: tool_name, operation, name, tool",
        "conflicting argument keys: args, arguments, params",
        "conflicting argument keys: args, arguments, params, parameters",
        "arguments must be a mapping",
        "conflicting intent keys: intent and intention",
        "intent must be a string",
        "conflicting shell payload keys: argv with command/cmd",
        "invalid shell command: command/cmd must be a non-empty string",
    }
)


def _format_yaml_parse_skip(index: int, block: str, parse_exc: yaml.YAMLError) -> str:
    problem = "yaml parse error"
    mark = getattr(parse_exc, "problem_mark", None)
    if mark is not None:
        problem += f" at line {mark.line + 1}, column {mark.column + 1}"
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    if lines:
        snippet = lines[0][:57] + "..." if len(lines[0]) > 60 else lines[0]
        problem += f" near `{snippet}`"
    if "argv:" in block:
        problem += (
            ' (hint: under `arguments`, use `argv: ["pwd"]` or indent a YAML list below `argv:`)'
        )
    return f"{index}. {problem}"


def _yaml_block_is_valid_plan(parsed: object, *, normalize_fn, validate_fn) -> bool:
    if isinstance(parsed, dict) and any(parsed.get(k) for k in ("command", "cmd")):
        return True
    tool_plan, err = normalize_fn(parsed)
    if tool_plan is None or err is not None:
        return False
    try:
        for item in tool_plan:
            validate_fn(item)
    except RuntimeError:
        return False
    return True


def _try_heal_yaml_block(block: str, *, normalize_fn, validate_fn) -> object | None:
    healed = heal_candidate_yaml(block)
    if healed is None:
        return None
    healed_parsed = safe_load_yaml(healed)
    return (
        healed_parsed
        if _yaml_block_is_valid_plan(
            healed_parsed, normalize_fn=normalize_fn, validate_fn=validate_fn
        )
        else None
    )


def _parse_and_heal_yaml(
    block: str, *, looks_callable: bool, normalize_fn, validate_fn
) -> tuple[object | None, yaml.YAMLError | None]:
    parsed, parse_exc = None, None
    try:
        parsed = safe_load_yaml(block)
    except yaml.YAMLError as exc:
        parse_exc = exc
    if (
        parsed is None
        or not _yaml_block_is_valid_plan(parsed, normalize_fn=normalize_fn, validate_fn=validate_fn)
    ) and looks_callable:
        healed_parsed = _try_heal_yaml_block(
            block, normalize_fn=normalize_fn, validate_fn=validate_fn
        )
        if healed_parsed is not None:
            parsed, parse_exc = healed_parsed, None
    return parsed, parse_exc


def extract_yaml_candidate_block(
    block: str,
    index: int,
    *,
    normalize_fn,
    validate_fn,
    build_candidate_fn,
    loose_candidate_fn,
) -> tuple[dict | None, str | None]:
    """Parse, heal, and validate one callable YAML fence body for ``/extract``."""
    looks_callable = any(
        token in block
        for token in ("tool_name:", "operation:", "name:", "tool:", "command:", "cmd:")
    )
    parsed, parse_exc = _parse_and_heal_yaml(
        block, looks_callable=looks_callable, normalize_fn=normalize_fn, validate_fn=validate_fn
    )
    if parsed is None and parse_exc is not None:
        return None, (_format_yaml_parse_skip(index, block, parse_exc) if looks_callable else None)
    if isinstance(parsed, dict):
        raw_cmd = (
            parsed.get("command") if isinstance(parsed.get("command"), str) else parsed.get("cmd")
        )
        if isinstance(raw_cmd, str) and (
            cleaned := raw_cmd.strip("\n") if "\n" in raw_cmd else raw_cmd.strip()
        ):
            return loose_candidate_fn(cleaned), None
    tool_plan, tool_plan_error = normalize_fn(parsed)
    if tool_plan is not None:
        candidate, invalid = build_candidate_fn(tool_plan)
        return (
            (None, f"{index}. invalid tool plan item: {invalid}")
            if (invalid is not None or candidate is None)
            else (candidate, None)
        )
    if looks_callable and tool_plan_error in _CALLABLE_SHAPE_ERRORS:
        return None, f"{index}. invalid callable block: {tool_plan_error}"
    return None, (
        f"{index}. callable-looking YAML block did not match supported shapes"
        if looks_callable
        else None
    )
