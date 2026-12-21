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

OPERATION_RE = re.compile(r"^(\s*)-\s+(operation|tool_name|name|tool):")
ARGS_RE = re.compile(r"^(\s*)(arguments|args|params|intent|intention):")
SUBKEY_RE = re.compile(
    r"^(\s*)(path|search_block|replacement_block|start_line|end_line|match_mode|"
    r"expected_count|search_indent|replacement_indent|ensure_trailing_newline|"
    r"content|patch|argv|cwd|timeout_s|env|script):"
)

SCALAR_KEYS = frozenset({"search_block", "replacement_block", "content", "patch"})
DELIM_RE = re.compile(
    r"^\s*(search_block|replacement_block|content|patch|path|start_line|end_line|match_mode|"
    r"expected_count|search_indent|replacement_indent|ensure_trailing_newline|intent|intention|"
    r"operation|tool_name|name|tool|arguments|args|params|parameters|argv|cwd|timeout_s|env|script|"
    r"-\s+(operation|tool_name|name|tool))\s*:"
)

# Matches an unquoted intent/intention scalar value containing a mid-value ": "
# (colon + space) — the lightweight-model phrase-colon misfire that breaks parsing.
# A trailing colon (value ending in ":") is intentionally NOT matched.
_INTENT_MID_COLON_RE = re.compile(
    r"^(?P<indent>[ \t]*)(?P<key>intent|intention): (?P<value>.+)$"
)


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
        lines[i] = f"{m.group('indent')}{m.group('key')}: \"{quoted}\""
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
            key_indent_str = key_match.group(1)
            key_indent = len(key_indent_str)
            key = key_match.group(2)
            rest = key_match.group(3).strip()

            chomper = "|"
            if rest.startswith("|-"):
                chomper = "|-"
            elif rest.startswith("|+"):
                chomper = "|+"
            elif rest.startswith(">"):
                chomper = ">"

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
                indicator = "|2" if chomper == "|" else f"{chomper[0]}2{chomper[1:]}"
                healed_lines.append(f"{key_indent_str}{key}: {indicator}")
                healed_lines.extend(shifted_body)
            else:
                healed_lines.append(f"{key_indent_str}{key}: {chomper}")
                healed_lines.extend(body_lines)
        else:
            healed_lines.append(line)
            i += 1

    healed = "\n".join(healed_lines)
    if block.endswith("\n"):
        healed += "\n"
    try:
        yaml.safe_load(healed)
        return healed
    except yaml.YAMLError:
        re_quoted = _requote_mid_colon_intent(healed)
        if re_quoted is None:
            return None
        try:
            yaml.safe_load(re_quoted)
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

    parsed = yaml.safe_load(healed)
    plan, err = normalize_tool_plan(parsed)
    return plan is not None and err is None


def heal_assistant_completion(content: str) -> str:
    """Heal malformed YAML code blocks inside an assistant completion."""
    if not isinstance(content, str) or not content:
        return content

    def _replace_match(match: re.Match[str]) -> str:
        body = match.group("body")
        if not _is_callable_block(body):
            return match.group(0)
        healed = heal_candidate_yaml(body)
        if healed is None or healed == body:
            return match.group(0)
        if not _validate_healed_yaml(healed):
            return match.group(0)
        return f"{match.group('open')}{healed}{match.group('close')}"

    healed_content, count = _YAML_FENCE_RE.subn(_replace_match, content)
    if count > 0:
        return healed_content

    # If no fences were present, check if the raw content itself is an unfenced tool call block
    if _is_callable_block(content):
        healed = heal_candidate_yaml(content)
        if healed is not None and healed != content and _validate_healed_yaml(healed):
            return healed

    return content


def load_state_seed_yaml(block: str) -> object:
    """Load a generated state seed, allowing reserved indicators in block values."""
    try:
        return yaml.safe_load(block)
    except ScannerError as original:
        candidate = _quote_state_seed_value(block, original)
        while candidate is not None:
            try:
                return yaml.safe_load(candidate)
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
    return block[:mark.index] + quoted + block[mark.index + len(value) :]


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


