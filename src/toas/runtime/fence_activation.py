"""Potency classification and declarative tool mapping for Markdown fences."""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping
from dataclasses import dataclass

from .markdown_fence import FenceAttribute, MarkdownFence, parse_attribute_spans

_BODY_MARKER_RE = re.compile(r"^(?:#|//|--)\s*toas:(?:\s+(?P<directive>.*))?$")

REGISTERED_TOOLSETS: frozenset[str] = frozenset({"toas"})
TOOLSET_FENCE_LANGUAGES: frozenset[str] = frozenset({"yaml", "json", "python"})

_LANGUAGE_ALIASES = {
    "bash": "bash",
    "json": "json",
    "powershell": "powershell",
    "python": "python",
    "sh": "bash",
    "shell": "bash",
    "sql": "sql",
    "yaml": "yaml",
}


def _ident(*keys: str) -> dict[str, str]:
    return {key: key for key in keys}


@dataclass(frozen=True)
class FenceToolSpec:
    """Declarative mapping from an active Markdown fence lane/verb to a TOAS tool call.

    Small structured arguments live in the fence info string (``key=value``);
    raw unescaped payload lives in the fenced body and binds to ``body_arg``.
    """

    name: str
    tool_name: str
    body_arg: str
    arg_map: Mapping[str, str]
    required_attrs: tuple[str, ...] = ()
    verb: str | None = None
    composable_with_exec: bool = False
    supports_bounds: bool = False
    body_mode: str = "raw"
    exec_mode: str | None = None


_SCRIPT_ARGS: dict[str, str] = _ident("runtime", "cwd", "streams", "sections", "max_blocks")
_BASH_ARGS: dict[str, str] = _ident(
    "runtime", "cwd", "streams", "sections", "max_blocks", "show_silent"
)
_WRITE_ARGS: dict[str, str] = {
    "path": "path",
    "overwrite": "force",
    "force": "force",
    "append": "append",
    "mode": "append",
}
_REPLACE_ARGS: dict[str, str] = _ident(
    "path",
    "match_mode",
    "expected_count",
    "search_indent",
    "replacement_indent",
    "ensure_trailing_newline",
)

# Declarative table of active fence-to-tool mappings. Adding a new big-arg fence
# verb is a 1-row entry here: small args come from the info string, raw body
# binds to ``body_arg``.
FENCE_TOOL_SPECS: dict[str, FenceToolSpec] = {
    "bash": FenceToolSpec(
        "bash",
        "shell_script",
        "script",
        _BASH_ARGS,
        supports_bounds=True,
        body_mode="bash_script",
        exec_mode="standard",
    ),
    "python": FenceToolSpec(
        "python",
        "python_script",
        "script",
        _SCRIPT_ARGS,
        supports_bounds=True,
        body_mode="script",
        exec_mode="standard",
    ),
    "powershell": FenceToolSpec(
        "powershell",
        "powershell_script",
        "script",
        _SCRIPT_ARGS,
        supports_bounds=True,
        body_mode="script",
        exec_mode="standard",
    ),
    "interpreter": FenceToolSpec(
        "interpreter",
        "interpreter_script",
        "script",
        _SCRIPT_ARGS,
        supports_bounds=True,
        body_mode="script",
        exec_mode="interpreter",
    ),
    "write": FenceToolSpec(
        "write",
        "write_file",
        "content",
        _WRITE_ARGS,
        required_attrs=("path",),
        verb="write",
        composable_with_exec=True,
    ),
    "replace": FenceToolSpec(
        "replace",
        "replace_block",
        "replacement_block",
        _REPLACE_ARGS,
        required_attrs=("path",),
        verb="replace",
    ),
}


@dataclass(frozen=True)
class FenceActivation:
    """Lane-neutral result of deciding whether a fence claims execution or materialization."""

    status: str
    language: str | None
    predicate: str
    reason: str
    toolset: str | None = None
    path: str | None = None
    ref: str | None = None
    verbs: frozenset[str] = frozenset()
    search: str | None = None
    stdin: str | None = None
    out: str | None = None
    err: str | None = None
    append_out: bool = False
    append_err: bool = False

    @property
    def has_write(self) -> bool:
        return "write" in self.verbs

    @property
    def has_exec(self) -> bool:
        return "exec" in self.verbs

    @property
    def has_replace(self) -> bool:
        return "replace" in self.verbs

    @property
    def toolsets(self) -> tuple[str, ...]:
        return tuple(self.toolset.split(",")) if self.toolset else ()

    @property
    def non_exec_verb(self) -> str | None:
        return next((verb for verb in self.verbs if verb != "exec"), None)


BOUND_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "head_lines",
        "max_bytes",
        "max_line_length",
        "max_lines",
        "spill_mode",
        "tail_lines",
        "timeout_s",
    }
)

_COMMON_ACTIVATION_ATTRIBUTES: frozenset[str] = (
    frozenset(
        {
            "append_err",
            "append_out",
            "continue_on_error",
            "err",
            "out",
            "ref",
            "search",
            "stdin",
            "toolset",
            "toolsets",
            "trailing_newline",
        }
    )
    | BOUND_ATTRIBUTES
)

_NONEMPTY_ACTIVATION_ATTRIBUTES: tuple[str, ...] = (
    "toolset",
    "toolsets",
    "path",
    "search",
    "stdin",
    "out",
    "err",
)


def _verb_specs() -> dict[str, FenceToolSpec]:
    return {spec.verb: spec for spec in FENCE_TOOL_SPECS.values() if spec.verb is not None}


def _allowed_attributes() -> frozenset[str]:
    spec_attrs = {
        attr for spec in FENCE_TOOL_SPECS.values() for attr in (*spec.arg_map, *spec.required_attrs)
    }
    return _COMMON_ACTIVATION_ATTRIBUTES | frozenset(spec_attrs)


def _validate_verbs(
    verb_tokens: list[str],
    non_exec_verbs: list[str],
    has_exec: bool,
    verb_specs: Mapping[str, FenceToolSpec],
) -> str | None:
    known_verbs = set(verb_specs) | {"exec"}
    if any(verb not in known_verbs for verb in verb_tokens):
        return "activation form has extra tokens"
    if len(verb_tokens) != len(set(verb_tokens)):
        return "activation form repeats a verb"
    if len(non_exec_verbs) > 1 or (
        non_exec_verbs and has_exec and not verb_specs[non_exec_verbs[0]].composable_with_exec
    ):
        blocking = next(
            (verb for verb in non_exec_verbs if not verb_specs[verb].composable_with_exec),
            non_exec_verbs[0],
        )
        return f"{blocking} fence cannot be combined with write or exec"
    return None


def _parse_append_flags(parsed: Mapping[str, str]) -> tuple[dict[str, bool], str | None]:
    append_flags = {"append_out": False, "append_err": False}
    for flag, channel in (("append_out", "out"), ("append_err", "err")):
        if flag not in parsed:
            continue
        if channel not in parsed:
            return append_flags, f"{flag} requires {channel} attribute"
        folded = parsed[flag].casefold()
        if folded not in {"true", "false"}:
            return append_flags, f"{flag} must be true or false"
        append_flags[flag] = folded == "true"
    return append_flags, None


def _validate_required_attributes(
    parsed: Mapping[str, str],
    non_exec_verbs: list[str],
    verb_specs: Mapping[str, FenceToolSpec],
) -> str | None:
    for key in _NONEMPTY_ACTIVATION_ATTRIBUTES:
        if key in parsed and not parsed[key].strip():
            return f"{key} value is empty"
    for verb in non_exec_verbs:
        for req in verb_specs[verb].required_attrs:
            if req not in parsed:
                return f"{verb} fence requires {req} attribute"
            if not parsed[req].strip():
                return f"{req} value is empty"
    return None


def _parse_activation_attributes(
    attr_tokens: list[str],
    non_exec_verbs: list[str],
    verb_specs: Mapping[str, FenceToolSpec],
) -> tuple[dict[str, str], dict[str, bool], str | None]:
    parsed: dict[str, str] = {}
    empty_flags = {"append_out": False, "append_err": False}
    error: str | None = None
    for attr in attr_tokens:
        key, value = attr.split("=", 1)
        if key in parsed:
            error = "activation form repeats an attribute"
            break
        parsed[key] = value
    if error is None and "persist" in parsed:
        error = (
            "persist attribute is retired; use `write path=<dest> exec` to save and run a script"
        )
    if error is None and (set(parsed) - _allowed_attributes()):
        error = "activation form has unknown attributes"
    if error is None:
        error = _validate_required_attributes(parsed, non_exec_verbs, verb_specs)
    if error is None and "toolset" in parsed and "toolsets" in parsed:
        error = "activation form cannot specify both toolset and toolsets"
    if error is None and "toolsets" in parsed:
        parsed["toolset"] = parsed.pop("toolsets")
    if error is None and non_exec_verbs and "toolset" in parsed:
        error = f"{non_exec_verbs[0]} fence cannot specify toolset"
    if error is not None:
        return parsed, empty_flags, error
    append_flags, flag_error = _parse_append_flags(parsed)
    return parsed, append_flags, flag_error


def _parse_toolsets(raw: str | None) -> tuple[tuple[str, ...], str | None]:
    if raw is None:
        return (), None
    seen: list[str] = []
    for part in raw.split(","):
        name = part.strip()
        if not name:
            return (), "toolset value is empty"
        if name not in REGISTERED_TOOLSETS:
            return (), "toolset is not registered"
        if name not in seen:
            seen.append(name)
    return tuple(seen), None


def _resolve_exec_language(
    language: str,
    predicate: str,
    parsed_attributes: Mapping[str, str],
) -> tuple[str, str, str | None, str | None]:
    """Return ``(canonical_language, effective_predicate, active_reason_override, error)``."""
    canonical = _LANGUAGE_ALIASES.get(language)
    toolset = parsed_attributes.get("toolset")
    if canonical is None:
        if toolset is None and parsed_attributes.get("runtime"):
            return language, "explicit-runtime", "unregistered language with explicit runtime", None
        return language, predicate, None, "language is not registered"
    error: str | None = None
    if canonical in {"yaml", "json"} or toolset is not None:
        _, error = _parse_toolsets(toolset)
        if error is None and canonical not in TOOLSET_FENCE_LANGUAGES:
            error = f"toolset fence is not supported for language {canonical}"
        disallowed = sorted(set(parsed_attributes) - {"toolset"})
        if error is None and disallowed:
            kind = "structured" if canonical in {"yaml", "json"} else "toolset"
            error = f"{kind} {canonical} fence does not accept header attribute(s): {', '.join(disallowed)}"
    return canonical, predicate, None, error


def _resolve_activation_toolset(
    has_exec: bool, canonical: str, parsed_attributes: Mapping[str, str]
) -> str | None:
    if has_exec and "toolset" in parsed_attributes:
        toolsets, _ = _parse_toolsets(parsed_attributes["toolset"])
        return ",".join(toolsets)
    return "toas" if (has_exec and canonical in {"yaml", "json"}) else None


@dataclass(frozen=True)
class _BodyMarker:
    marker_index: int
    line_end: int
    directive: str | None
    directive_offset: int
    tokens: tuple[str, ...]
    token_error: str | None = None


def _is_plain_language_fence(fence: MarkdownFence) -> bool:
    return len(fence.info_tokens) == 1 and fence.info_tokens[0].casefold() not in {
        "inert",
        "toas-output",
    }


def _parse_body_marker(fence: MarkdownFence) -> _BodyMarker | None:
    lines = fence.body.splitlines(keepends=True)
    if not lines:
        return None
    marker_index = 1 if (len(lines) > 1 and lines[0].startswith("#!")) else 0
    raw_line = lines[marker_index].rstrip("\r\n")
    match = _BODY_MARKER_RE.match(raw_line)
    if match is None:
        return None
    line_start = sum(len(line) for line in lines[:marker_index])
    line_end = line_start + len(raw_line)
    directive = match.group("directive")
    if directive is None or not directive.strip():
        return _BodyMarker(
            marker_index, line_end, None, line_end, (), "body activation marker is empty"
        )
    directive_offset = line_start + match.start("directive")
    try:
        tokens = tuple(shlex.split(directive))
    except ValueError as exc:
        return _BodyMarker(
            marker_index,
            line_end,
            directive,
            directive_offset,
            (),
            f"malformed body activation marker: {exc}",
        )
    return _BodyMarker(marker_index, line_end, directive, directive_offset, tokens)


def resolve_fence_activation_tokens(fence: MarkdownFence) -> tuple[str, ...]:
    """Return effective activation tokens from the fence header or leading body marker."""
    if len(fence.info_tokens) > 1:
        return fence.info_tokens[1:]
    if _is_plain_language_fence(fence):
        marker = _parse_body_marker(fence)
        if marker is not None and marker.token_error is None:
            return marker.tokens
    return ()


def resolve_fence_body_text(fence: MarkdownFence) -> str:
    """Return fence body with any active-eligible leading body marker line stripped."""
    if not _is_plain_language_fence(fence):
        return fence.body
    marker = _parse_body_marker(fence)
    if marker is None:
        return fence.body
    lines = fence.body.splitlines(keepends=True)
    return "".join(lines[: marker.marker_index] + lines[marker.marker_index + 1 :])


def body_marker_timeout_target(
    fence: MarkdownFence,
) -> tuple[int, tuple[FenceAttribute, ...] | None] | None:
    """Return ``(insert_offset, attribute_spans)`` for a body-marker fence, or ``None``."""
    if not _is_plain_language_fence(fence):
        return None
    marker = _parse_body_marker(fence)
    if marker is None or marker.directive is None or marker.token_error is not None:
        return None
    body_start = fence.closing_offset - len(fence.body)
    attributes = parse_attribute_spans(
        marker.directive,
        base_offset=body_start + marker.directive_offset,
        expected_tokens=marker.tokens,
        start_index=0,
    )
    return body_start + marker.line_end, attributes


def _has_known_verb(tokens: tuple[str, ...], known_verbs: set[str]) -> bool:
    return any("=" not in token and token.casefold() in known_verbs for token in tokens)


def _resolve_activation_source(
    fence: MarkdownFence,
    language: str,
    header_tokens: tuple[str, ...],
    known_verbs: set[str],
) -> tuple[str, ...] | FenceActivation:
    body_marker = _parse_body_marker(fence)
    if header_tokens:
        if not _has_known_verb(header_tokens, known_verbs):
            return FenceActivation("inert", language, "none", "no activation marker")
        if body_marker is not None:
            return FenceActivation(
                "unsupported",
                language,
                "conflict",
                "conflicting activation markers in fence header and body",
            )
        return header_tokens
    if body_marker is None:
        return FenceActivation("inert", language, "none", "no activation marker")
    body_error = body_marker.token_error or (
        None
        if _has_known_verb(body_marker.tokens, known_verbs)
        else "body activation marker requires an activation verb"
    )
    if body_error is not None:
        return FenceActivation("unsupported", language, "body-marker", body_error)
    return body_marker.tokens


def _activation_reason(
    non_exec_verbs: list[str], has_exec: bool, reason_override: str | None
) -> str:
    if reason_override is not None:
        return reason_override
    if non_exec_verbs and has_exec:
        return f"explicit {non_exec_verbs[0]} and exec markers"
    if non_exec_verbs:
        return f"explicit {non_exec_verbs[0]} marker"
    return "explicit exec marker"


def _activation_predicate(
    non_exec_verbs: list[str],
    has_exec: bool,
    verb_specs: Mapping[str, FenceToolSpec],
) -> str:
    if not non_exec_verbs:
        return "explicit-exec"
    primary = non_exec_verbs[0]
    if has_exec and verb_specs[primary].composable_with_exec:
        return f"explicit-{primary}-exec"
    return f"explicit-{primary}"


def _classify_tokens(
    language: str,
    activation_tokens: tuple[str, ...],
    verb_specs: Mapping[str, FenceToolSpec],
    known_verbs: set[str],
) -> FenceActivation:
    verb_tokens = [token.casefold() for token in activation_tokens if "=" not in token]
    matched_verbs = [verb for verb in verb_tokens if verb in known_verbs]
    has_exec = "exec" in matched_verbs
    non_exec_verbs = [verb for verb in matched_verbs if verb != "exec"]
    predicate = _activation_predicate(non_exec_verbs, has_exec, verb_specs)

    error = _validate_verbs(verb_tokens, non_exec_verbs, has_exec, verb_specs)
    if error is not None:
        return FenceActivation("unsupported", language, predicate, error)

    parsed_attributes, append_flags, error = _parse_activation_attributes(
        [token for token in activation_tokens if "=" in token], non_exec_verbs, verb_specs
    )
    if error is not None:
        return FenceActivation("unsupported", language, predicate, error)

    reason_override = None
    if has_exec:
        canonical, predicate, reason_override, error = _resolve_exec_language(
            language, predicate, parsed_attributes
        )
        if error is not None:
            return FenceActivation("unsupported", canonical, predicate, error)
    else:
        canonical = _LANGUAGE_ALIASES.get(language) or language

    return FenceActivation(
        "active",
        canonical,
        predicate,
        _activation_reason(non_exec_verbs, has_exec, reason_override),
        toolset=_resolve_activation_toolset(has_exec, canonical, parsed_attributes),
        path=parsed_attributes.get("path"),
        ref=parsed_attributes.get("ref"),
        verbs=frozenset(matched_verbs),
        search=parsed_attributes.get("search"),
        stdin=parsed_attributes.get("stdin"),
        out=parsed_attributes.get("out"),
        err=parsed_attributes.get("err"),
        append_out=append_flags["append_out"],
        append_err=append_flags["append_err"],
    )


def classify_fence_activation(fence: MarkdownFence | None) -> FenceActivation:
    if fence is None:
        return FenceActivation("malformed", None, "structure", "no closed fence was available")

    tokens = fence.info_tokens
    if not tokens:
        return FenceActivation("inert", None, "none", "no activation marker")
    language = tokens[0].casefold()
    if language in {"inert", "toas-output"} or "inert" in {
        token.casefold() for token in tokens[1:]
    }:
        return FenceActivation("inert", language, "explicit-inert", "explicit inert fence form")

    verb_specs = _verb_specs()
    known_verbs = set(verb_specs) | {"exec"}
    resolved = _resolve_activation_source(fence, language, tokens[1:], known_verbs)
    if isinstance(resolved, FenceActivation):
        return resolved
    return _classify_tokens(language, resolved, verb_specs, known_verbs)
