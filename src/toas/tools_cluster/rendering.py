import json
import os
import re
import shlex
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from functools import partial
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

from ..config import SpillPolicy
from ..runtime.action_plan import normalize_warnings
from ..shell_grants import compound_shell_command_count
from .output_readers import parse_reader_command, resolve_reader_line_bounds
from .output_sections import (
    SectionRenderOptions,
    render_sectioned_output,
    workspace_root_from_result,
)
from .registry import SCRIPT_WORKSPACE_ROOT
from .search_paths import normalize_workspace_path, resolve_read_file_display, search_render_base
from .spill_ops import extract_spill_preview

_SINGLE_TURN_EPHEMERAL: ContextVar[bool] = ContextVar("toas_single_turn_ephemeral", default=False)
_ACTIVE_SPILL_POLICY: ContextVar[object | None] = ContextVar("toas_active_spill_policy", default=None)
_SPILL_OBSERVATIONS: ContextVar[list[dict] | None] = ContextVar("toas_spill_observations", default=None)
_SPILL_TOOL_NAME: ContextVar[str | None] = ContextVar("toas_spill_tool_name", default=None)
_RESULT_SPILL: ContextVar["SpillRequest | None"] = ContextVar("toas_result_spill", default=None)
_LIMITS_SEEN: ContextVar[list[tuple[bool, "ResolvedSpill"]] | None] = ContextVar("toas_limits_seen", default=None)
_SPILL_RESULTS: ContextVar[dict[int, tuple[dict, dict]] | None] = ContextVar("toas_spill_results", default=None)


@contextmanager
def _limits_report() -> Iterator[list[tuple[bool, "ResolvedSpill"]]]:
    """Collect the (spilled, settings) of each block rendered, to report limits once per result."""
    seen: list[tuple[bool, ResolvedSpill]] = []
    token = _LIMITS_SEEN.set(seen)
    try:
        yield seen
    finally:
        _LIMITS_SEEN.reset(token)


def _limits_line(seen: list[tuple[bool, "ResolvedSpill"]]) -> str | None:
    """The limits note for an unspilled result, emitted only when a safety brake clamped a limit."""
    if any(spilled for spilled, _ in seen):
        return None
    notes = dict.fromkeys(settings.describe() for _, settings in seen if settings.clamped_from)
    return "\n".join(notes) or None


@contextmanager
def collect_result_spill_telemetry() -> Iterator[None]:
    token = _SPILL_RESULTS.set({})
    try:
        yield
    finally:
        _SPILL_RESULTS.reset(token)


def result_spill_telemetry(result: dict) -> Iterator[dict]:
    captured = _SPILL_RESULTS.get()
    if captured is None:
        return
    entry = captured.get(id(result))
    if entry is not None:
        yield entry[1]
    if result.get("tool_name") == "procedure":
        for child in result.get("results", []):
            yield from result_spill_telemetry(child)


def get_active_spill_policy():
    active = _ACTIVE_SPILL_POLICY.get()
    if active is not None:
        return active
    from ..config import SpillPolicy

    return SpillPolicy()


@contextmanager
def active_spill_policy(policy) -> Iterator[None]:
    token = _ACTIVE_SPILL_POLICY.set(policy)
    try:
        yield
    finally:
        _ACTIVE_SPILL_POLICY.reset(token)


def is_single_turn_ephemeral() -> bool:
    if os.environ.get("TOAS_SINGLE_TURN_EPHEMERAL", "").strip().lower() in {"1", "true", "yes", "on"}:
        return True
    return _SINGLE_TURN_EPHEMERAL.get()


@contextmanager
def active_single_turn_ephemeral(enabled: bool = True) -> Iterator[None]:
    token = _SINGLE_TURN_EPHEMERAL.set(enabled)
    try:
        yield
    finally:
        _SINGLE_TURN_EPHEMERAL.reset(token)

_LANGUAGE_BY_EXTENSION = {
    ".bash": "bash",
    ".c": "c",
    ".cc": "cpp",
    ".cfg": "ini",
    ".conf": "ini",
    ".cpp": "cpp",
    ".css": "css",
    ".csv": "csv",
    ".go": "go",
    ".h": "c",
    ".hpp": "cpp",
    ".html": "html",
    ".ini": "ini",
    ".java": "java",
    ".js": "javascript",
    ".json": "json",
    ".jsx": "jsx",
    ".md": "markdown",
    ".py": "python",
    ".rs": "rust",
    ".sh": "bash",
    ".sql": "sql",
    ".toml": "toml",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".txt": "text",
    ".vim": "vim",
    ".xml": "xml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".zsh": "zsh",
}

_LANGUAGE_BY_NAME = {
    "Dockerfile": "dockerfile",
    "Makefile": "makefile",
}


def render_shell_result(result: dict, *, status: str, tool_name: str) -> str:
    with _limits_report() as seen:
        lines = _shell_result_lines(result, status=status, tool_name=tool_name)
    if note := _limits_line(seen):
        lines.insert(1, note)
    return "\n".join(lines)


def redirect_target_display(target: str) -> str:
    return target if target.isprintable() else json.dumps(target)


def _render_shell_stream(result: dict, *, stream: str, tool_name: str, spill: "SpillRequest") -> str:
    content, sections_mode = result[stream], result.get("sections")
    renderer = partial(render_fenced_output, kind=stream, source=f"tool.{tool_name}", spill=spill)
    if sections_mode in {"auto", "xtrace"}:
        options = SectionRenderOptions.from_result(
            result, stream=stream, tool_name=tool_name, render_block=renderer, fence_for=_sized_backtick_fence,
            render_reader=lambda *, bounded=False, **kw: render_import_block(spill=replace(spill, bounded=bounded or spill.bounded), **kw),
        )
        if (sectioned := render_sectioned_output(content, options=options)) is not None:
            return sectioned
    if stream == "stdout" and result.get("streams") != "combined" and (import_block := render_shell_stdout_import_block(result, spill=spill)) is not None:
        return import_block
    return renderer(content=content)


def _shell_result_lines(result: dict, *, status: str, tool_name: str) -> list[str]:
    lines = [f"[{status}] {tool_name}: {result['summary']}"]
    if script_path := result.get("script_path"):
        if "persist" in result:
            label = "retained" if result["persist"] else "temporary"
        elif result.get("artifact_id"):
            label = "scratch artifact"
        else:
            label = "existing file"
        lines.append(f"Script path ({label}): {json.dumps(script_path)}")
    if status == "ERROR":
        detail = str(result.get("error") or result.get("summary") or "")
        if hint := _repair_hint_for_error(tool_name=tool_name, detail=detail):
            lines.extend(["next valid shape:", hint])

    spill = SpillRequest.from_result(result)

    if result.get("out_redirected"):
        target = result["out_target"]
        lines.append(f"stdout redirected to {redirect_target_display(target)}")
    elif result.get("stdout"):
        if rendered_stdout := _render_shell_stream(result, stream="stdout", tool_name=tool_name, spill=spill):
            lines.append("combined output:" if result.get("streams") == "combined" else "stdout:")
            lines.append(rendered_stdout)
    if result.get("err_redirected"):
        target = result["err_target"]
        lines.append(f"stderr redirected to {redirect_target_display(target)}")
    elif result.get("stderr"):
        if rendered_stderr := _render_shell_stream(result, stream="stderr", tool_name=tool_name, spill=spill):
            lines.append("stderr:")
            lines.append(rendered_stderr)
    return lines


def render_read_file_success(
    result: dict,
    *,
    status: str,
    tool_name: str,
    allow_spill: bool = True,
    scratch_dir: Path | None = None,
) -> str:
    clean_path, summary, line_start, line_end = resolve_read_file_display(result, workspace_root=SCRIPT_WORKSPACE_ROOT.get())
    is_scratch = Path(str(result["path"])).resolve().is_relative_to((scratch_dir or default_scratch_dir()).resolve())
    spill = SpillRequest.from_result(result, bounded=is_scratch)
    with _limits_report() as seen:
        block = render_import_block(
            content=str(result.get("display_content", result["content"])),
            path=clean_path,
            source="workspace",
            language=infer_fence_language(clean_path),
            line_start=line_start,
            line_end=line_end,
            allow_spill=allow_spill,
            scratch_dir=scratch_dir,
            spill=spill,
        )
    note = _limits_line(seen)
    return f"[{status}] {tool_name}: {summary}\n" + (f"{note}\n" if note else "") + block


def infer_fence_language(path: str | None) -> str:
    if not isinstance(path, str) or not path:
        return "text"
    name = PurePosixPath(path).name
    if name in _LANGUAGE_BY_NAME:
        return _LANGUAGE_BY_NAME[name]
    return _LANGUAGE_BY_EXTENSION.get(PurePosixPath(path).suffix.lower(), "text")


@dataclass(frozen=True)
class SpillRequest:
    """Declared spill settings for one render; None means undeclared (fall through)."""

    threshold_lines: int | None = None
    threshold_bytes: int | None = None
    preview_lines: int | None = None
    spill_mode: str | None = None
    head_lines: int | None = None
    tail_lines: int | None = None
    elide_duplicates: bool | None = None
    max_line_width: int | None = None
    max_preview_bytes: int | None = None
    bounded: bool = False

    @classmethod
    def from_result(cls, result: dict, *, bounded: bool = False) -> "SpillRequest":
        ints = ("threshold_lines", "threshold_bytes", "preview_lines", "head_lines", "tail_lines", "max_line_width", "max_preview_bytes")
        declared: dict = {key: int(result[key]) for key in ints if result.get(key) is not None}
        if result.get("elide_duplicates") is not None:
            declared["elide_duplicates"] = bool(result["elide_duplicates"])
        if result.get("spill_mode") is not None:
            declared["spill_mode"] = str(result["spill_mode"])
        return cls(bounded=bounded or result.get("bounded") is True, **declared)


_LIMIT_ROWS = (
    ("threshold_lines", "{} lines", True),
    ("threshold_bytes", "{} bytes", True),
    ("preview_lines", "preview {} lines", False),
    ("max_preview_bytes", "preview {} bytes", False),
)


@dataclass(frozen=True)
class ResolvedSpill:
    threshold_lines: int
    threshold_bytes: int
    mode: str
    head_lines: int
    tail_lines: int
    elide_duplicates: bool
    preview_lines: int
    max_line_width: int
    max_preview_bytes: int
    sources: dict[str, str] = field(default_factory=dict)
    clamped_from: dict[str, int] = field(default_factory=dict)
    safety_brakes: dict[str, int] = field(default_factory=dict)

    def describe(self) -> str:
        """`Limits: ...` text: thresholds always; preview limits only when not the default."""
        parts = []
        for name, template, always in _LIMIT_ROWS:
            if not always and self.sources[name] == "default":
                continue
            notes = [self.sources[name]]
            if name in self.clamped_from:
                notes.append(f"clamped from {self.clamped_from[name]} by safety brake {self.safety_brakes[name]}")
            parts.append(f"{template.format(getattr(self, name))} ({', '.join(notes)})")
        return f"Limits: {', '.join(parts)}"


# A layer is (source label, value layer, layer whose set fields earn the label).
def _pick(field_name: str, *layers: tuple[str, Any, Any]) -> tuple[Any, str]:
    for label, layer, raw in layers:
        if layer is not None and (value := getattr(layer, field_name)) is not None:
            return value, label if getattr(raw, field_name) is not None else "default"
    raise LookupError(field_name)  # pragma: no cover - the base policy always sets every field


def _scale_head_tail(head: int, tail: int, preview_lines: int) -> tuple[int, int]:
    """Scale undeclared head/tail budgets proportionally to fill a declared preview_lines."""
    total = head + tail
    if total <= 0 or total >= preview_lines:
        return head, tail
    if head == 0:
        return 0, preview_lines
    if tail == 0:
        return preview_lines, 0
    scaled_head = max(1, min(preview_lines - 1, round(preview_lines * head / total)))
    return scaled_head, preview_lines - scaled_head


def resolve_spill_settings(request: SpillRequest, *, kind: str, policy: SpillPolicy | None = None) -> ResolvedSpill:
    """Pick each spill setting once, for thresholding and for preview extraction alike.

    One order per field: the declared value, then the named profile, then (thresholds
    only, when boundedness was detected) the bounded profile, then the base policy. A
    declared value is honored as given, including ``preview_lines=0``. The safety
    brake then clamps thresholds and ``preview_lines``. When ``preview_lines`` is
    declared and neither ``head_lines`` nor ``tail_lines`` is declared, head/tail
    budgets smaller than ``preview_lines`` scale proportionally to fill it while
    preserving the active ratio. When ``preview_lines`` or ``threshold_bytes`` is
    declared without an explicit ``max_preview_bytes``, ``max_preview_bytes`` lifts
    to ``threshold_bytes`` so the preview is not prematurely chopped at the default
    byte cap. The result also records where each threshold and preview limit came
    from, and the unclamped value of any limit the brake cut.
    """
    policy = policy or get_active_spill_policy()
    spill_mode = request.spill_mode
    named = policy.resolve_profile(spill_mode) if spill_mode and spill_mode in policy.profiles else None
    raw_named = policy.profiles.get(spill_mode or "")
    bounded = policy.resolve_profile("bounded") if request.bounded else None
    declared = ("declared", request, request)
    named_layer = (f"named profile {spill_mode}", named, raw_named)
    bounded_layer = ("bounded profile", bounded, policy.profiles.get("bounded"))
    base = ("default", policy, policy)
    layers = (declared, named_layer, base)
    picks = {
        **{name: _pick(name, declared, named_layer, bounded_layer, base) for name in ("threshold_lines", "threshold_bytes")},
        **{
            name: _pick(name, *layers)
            for name in ("head_lines", "tail_lines", "elide_duplicates", "preview_lines", "max_line_width", "max_preview_bytes")
        },
    }
    brakes = {
        "threshold_lines": policy.safety_brake_lines,
        "threshold_bytes": policy.safety_brake_bytes,
        "preview_lines": policy.safety_brake_lines,
    }
    values = {name: value for name, (value, _) in picks.items()}
    clamped_from = {name: values[name] for name, brake in brakes.items() if values[name] > brake}
    values.update({name: min(values[name], brake) for name, brake in brakes.items()})
    if request.preview_lines is not None and request.head_lines is None and request.tail_lines is None:
        values["head_lines"], values["tail_lines"] = _scale_head_tail(
            values["head_lines"], values["tail_lines"], values["preview_lines"]
        )
    if (
        request.max_preview_bytes is None
        and (request.preview_lines is not None or request.threshold_bytes is not None)
        and values["max_preview_bytes"] < values["threshold_bytes"]
    ):
        values["max_preview_bytes"] = values["threshold_bytes"]
    return ResolvedSpill(
        mode=(named and named.mode) or spill_mode or (policy.default_mode if kind in {"stdout", "stderr", "shell"} else "head"),
        sources={name: source for name, (_, source) in picks.items()},
        clamped_from=clamped_from,
        safety_brakes=brakes,
        **values,
    )


def _format_size(byte_count: int) -> str:
    if byte_count >= 1024 * 1024:
        return f"{byte_count / (1024 * 1024):.1f} MB"
    if byte_count >= 1024:
        return f"{round(byte_count / 1024)} KB"
    return f"{byte_count} B"


def default_scratch_dir() -> Path:
    return Path(".toas/scratch")


def spill_inert_block(  # noqa: PLR0913
    content: str,
    *,
    kind: str,
    language: str = "text",
    scratch_dir: Path | None = None,
    block_id: str | None = None,
    single_turn_ephemeral: bool | None = None,
    ephemeral: bool | None = None,
    spill: SpillRequest | None = None,
) -> tuple[str, str, str]:
    """Spill an oversized inert block to a scratch file and return (spilled_text, rel_path, block_id)."""
    if single_turn_ephemeral is None:
        single_turn_ephemeral = ephemeral
    if single_turn_ephemeral is None:
        is_ephemeral = is_single_turn_ephemeral()
    else:
        is_ephemeral = bool(single_turn_ephemeral)

    content = content.replace("\r\n", "\n").replace("\r", "\n")
    effective_block_id = block_id or f"ib_{sha256(content.encode('utf-8')).hexdigest()[:16]}"
    target_dir = scratch_dir or default_scratch_dir()
    try:
        scratch_rel_path = (target_dir.resolve().relative_to(Path.cwd().resolve()) / f"{effective_block_id}.txt").as_posix()
    except Exception:
        scratch_rel_path = f".toas/scratch/{effective_block_id}.txt"

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / f"{effective_block_id}.txt").write_bytes(content.encode("utf-8"))
    except OSError:
        pass

    lines = content.splitlines()
    total_lines = len(lines)
    total_bytes = len(content.encode("utf-8"))
    size_str = _format_size(total_bytes)

    settings = resolve_spill_settings(spill or SpillRequest(), kind=kind)

    preview_res = extract_spill_preview(
        lines,
        mode=settings.mode,
        preview_lines=settings.preview_lines,
        head_lines=settings.head_lines,
        tail_lines=settings.tail_lines,
        elide_duplicates=settings.elide_duplicates,
        max_line_width=settings.max_line_width,
        max_preview_bytes=settings.max_preview_bytes,
        scratch_rel_path=scratch_rel_path,
    )
    preview_body = "\n".join(preview_res.lines) + "\n" if preview_res.lines else ""
    remaining_lines = preview_res.omitted_lines

    banner = f"Output exceeded threshold ({size_str}, {total_lines} lines). {settings.describe()}."
    info_parts = [
        f"block_id={effective_block_id}",
        f'path="{scratch_rel_path}"',
        preview_res.range_summary,
        f"mode={settings.mode}",
    ]
    if remaining_lines > 0:
        if is_ephemeral:
            trailer_head = (
                f"{remaining_lines} lines remaining "
                "(under single-turn ephemerality, reading only the tail drops the previewed head unless persisted into state) in:"
            )
        else:
            trailer_head = f"{remaining_lines} lines remaining in:"
    else:
        trailer_head = f"Truncated by byte size ({size_str}); full output in:"
    trailer = f"{trailer_head}\n{scratch_rel_path}"

    fenced = _format_fenced_block(language=language, kind=kind, attrs=info_parts, body=preview_body)
    return f"{banner}\n\n{fenced}\n{trailer}", scratch_rel_path, effective_block_id


def render_fenced_output(  # noqa: PLR0913
    *,
    content: str,
    kind: str,
    source: str = "",
    potency: str = "inert",
    language: str = "text",
    path: str | None = None,
    status: str | None = None,
    line_start: int | None = None,
    line_end: int | None = None,
    block_id: str | None = None,
    allow_spill: bool | None = None,
    scratch_dir: Path | None = None,
    single_turn_ephemeral: bool | None = None,
    ephemeral: bool | None = None,
    spill: SpillRequest | None = None,
) -> str:
    original_bytes = len(content.encode("utf-8"))
    original_lines = len(content.splitlines())
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    lines = content.splitlines()
    total_lines = len(lines)
    total_bytes = len(content.encode("utf-8"))

    spill = spill or _RESULT_SPILL.get() or SpillRequest()
    settings = resolve_spill_settings(spill, kind=kind)
    should_allow_spill = (kind in {"result", "stdout", "stderr"} and not source.startswith("command.")) if allow_spill is None else allow_spill
    spilled = should_allow_spill and (total_lines > settings.threshold_lines or total_bytes > settings.threshold_bytes)
    if should_allow_spill and (seen := _LIMITS_SEEN.get()) is not None:
        seen.append((bool(spilled), settings))
    observations = _SPILL_OBSERVATIONS.get()
    if should_allow_spill and observations is not None:
        obs = {
            "observation_id": uuid4().hex,
            "tool_name": _SPILL_TOOL_NAME.get() or (source[5:] if source.startswith("tool.") else "other"),
            "original_lines": original_lines,
            "original_bytes": original_bytes,
            "spilled": bool(spilled),
        }
        if spilled:
            obs["block_id"] = block_id or f"ib_{sha256(content.encode('utf-8')).hexdigest()[:16]}"
        observations.append(obs)
    if spilled:
        spilled_text, _, _ = spill_inert_block(
            content,
            kind=kind,
            language=language,
            scratch_dir=scratch_dir,
            block_id=block_id,
            single_turn_ephemeral=single_turn_ephemeral,
            ephemeral=ephemeral,
            spill=spill,
        )
        return spilled_text

    if block_id:
        target_dir = scratch_dir or default_scratch_dir()
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            scratch_file = target_dir / f"{block_id}.txt"
            if not scratch_file.exists():
                scratch_file.write_bytes(content.encode("utf-8"))
        except OSError:
            pass

    if kind in {"result", "stdout", "stderr"} and settings.max_line_width and settings.max_line_width > 0:
        if any(len(line) > settings.max_line_width for line in lines):
            from .spill_ops import truncate_line

            truncated_lines = [truncate_line(line, settings.max_line_width) for line in lines]
            content = "\n".join(truncated_lines)
            if not content.endswith("\n") and lines:
                content += "\n"

    attrs = [f"source={_format_fence_attr(source)}", f"potency={potency}"]
    if path:
        attrs.append(f"path={_format_fence_attr(path)}")
    if line_start is not None:
        attrs.append(f"line_start={line_start}")
    if line_end is not None:
        attrs.append(f"line_end={line_end}")
    if block_id:
        attrs.append(f"block_id={_format_fence_attr(block_id)}")
    if status:
        attrs.append(f"status={status}")
    body = content if content.endswith("\n") else f"{content}\n"
    return _format_fenced_block(language=language, kind=kind, attrs=attrs, body=body)


def render_import_block(  # noqa: PLR0913
    *,
    content: str,
    path: str | None = None,
    source: str | None = None,
    language: str | None = None,
    kind: str = "file",
    line_start: int | None = None,
    line_end: int | None = None,
    block_id: str | None = None,
    allow_spill: bool | None = None,
    scratch_dir: Path | None = None,
    single_turn_ephemeral: bool | None = None,
    ephemeral: bool | None = None,
    spill: SpillRequest | None = None,
) -> str:
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    effective_source = source or "workspace"
    is_bounded = line_start is not None or line_end is not None
    spill = replace(spill or SpillRequest(), bounded=is_bounded or bool(spill and spill.bounded))
    return render_fenced_output(
        content=content,
        kind=kind,
        source=effective_source,
        potency="inert",
        language=language or infer_fence_language(path),
        path=path,
        line_start=line_start,
        line_end=line_end,
        block_id=block_id or stable_import_block_id(
            kind=kind,
            path=path,
            source=effective_source,
            line_start=line_start,
            line_end=line_end,
            content=content,
        ),
        allow_spill=allow_spill,
        scratch_dir=scratch_dir,
        single_turn_ephemeral=single_turn_ephemeral,
        ephemeral=ephemeral,
        spill=spill,
    )


def render_shell_stdout_import_block(result: dict, *, spill: SpillRequest | None = None) -> str | None:
    if not result.get("ok"):
        return None
    stdout = result.get("stdout")
    if not isinstance(stdout, str) or not stdout:
        return None
    argv = result.get("argv")
    if not isinstance(argv, list) or not all(isinstance(part, str) for part in argv):
        return None
    command = _shell_command_parts(argv)
    reader = parse_reader_command(command) if command else None
    if reader is None:
        return None
    workspace_root = workspace_root_from_result(result) or SCRIPT_WORKSPACE_ROOT.get()
    clean_path = normalize_workspace_path(reader.path, cwd=result.get("cwd"), workspace_root=workspace_root)
    line_start, line_end = resolve_reader_line_bounds(reader, stdout)
    return render_import_block(
        content=stdout,
        path=clean_path,
        source=_shell_source_text(argv),
        line_start=line_start,
        line_end=line_end,
        spill=replace(spill or SpillRequest(), bounded=reader.bounded or bool(spill and spill.bounded)),
    )


def _format_fenced_block(*, language: str, kind: str, attrs: list[str], body: str) -> str:
    fence = _sized_backtick_fence(body)
    header = " ".join([language, "toas-output", f"kind={kind}", *attrs])
    return f"{fence}{header}\n{body}{fence}"


def _sized_backtick_fence(content: str) -> str:
    max_run = max((len(match.group(0)) for match in re.finditer(r"`+", content)), default=0)
    return "`" * max(3, max_run + 1)


def _format_fence_attr(value: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_./:@+-]+", value):
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def stable_import_block_id(
    *,
    kind: str,
    path: str | None,
    source: str,
    line_start: int | None,
    line_end: int | None,
    content: str,
) -> str:
    payload = "\x1f".join(
        [
            kind,
            path or "",
            source,
            "" if line_start is None else str(line_start),
            "" if line_end is None else str(line_end),
            content,
        ]
    )
    return f"ib_{sha256(payload.encode('utf-8')).hexdigest()[:16]}"


def _shell_command_parts(argv: list[str]) -> list[str]:
    if len(argv) >= 3 and argv[0] in {"sh", "bash", "zsh"} and argv[1] in {"-lc", "-ic", "-c"}:
        if compound_shell_command_count(argv[2]) > 1:
            return []
        try:
            return shlex.split(argv[2])
        except ValueError:
            return []
    return argv


def _shell_source_text(argv: object) -> str:
    if not isinstance(argv, list) or not all(isinstance(part, str) for part in argv):
        return "shell"
    command = _shell_command_parts(argv)
    return shlex.join(command or argv)


def render_search_success(result: dict, *, status: str, tool_name: str) -> str:
    content = result.get("content", "")
    if content:
        excerpt_blocks = render_search_excerpt_blocks(result)
        if excerpt_blocks:
            return f"[{status}] {tool_name}: {result['summary']}\n" + "\n".join(excerpt_blocks)
        fenced_content = render_fenced_output(
            content=content,
            kind="result",
            source=f"tool.{tool_name}",
            potency="inert",
        )
        return f"[{status}] {tool_name}: {result['summary']}\n{fenced_content}"
    return f"[{status}] {tool_name}: {result['summary']}"


def render_search_error(result: dict, *, status: str, tool_name: str) -> str:
    rendered_error = render_default_error(result, status=status, tool_name=tool_name)
    excerpt_blocks = render_search_excerpt_blocks(result)
    if not excerpt_blocks:
        return rendered_error
    return f"{rendered_error}\npartial matches:\n" + "\n".join(excerpt_blocks)


def _make_relative(path: str, base: str | None) -> str:
    if not isinstance(path, str) or not isinstance(base, str):
        return path
    try:
        if os.path.isfile(base):
            return os.path.relpath(path, os.path.dirname(base))
        return os.path.relpath(path, base)
    except (ValueError, OSError):
        return path


def render_search_excerpt_blocks(result: dict) -> list[str]:
    matches = result.get("matches")
    if not isinstance(matches, list):
        content = result.get("content")
        matches = content.splitlines() if isinstance(content, str) else []
    if not matches:
        return []

    groups: dict[str, list[tuple[int, str]]] = {}
    search_base = search_render_base(result)

    for raw_match in matches:
        parsed = _parse_search_match(raw_match)
        if parsed is None:
            return []
        path, line_no, text = parsed
        rel_path = Path(_make_relative(path, search_base)).as_posix()

        groups.setdefault(rel_path, []).append((line_no, text))

    if not groups:
        return []

    sorted_paths = sorted(groups.keys())
    lines: list[str] = []
    for path in sorted_paths:
        if lines:
            lines.append("")
        lines.append(path)
        for line_no, text in sorted(groups[path], key=lambda x: x[0]):
            lines.append(f"    {line_no}: {text}")

    content = "\n".join(lines) + "\n"

    block_id = f"ib_{sha256(content.encode('utf-8')).hexdigest()[:16]}"

    return [
        render_fenced_output(
            content=content,
            kind="result",
            source="tool.search",
            potency="inert",
            language="python",
            path=None,
            block_id=block_id,
        )
    ]


def _parse_search_match(raw_match: object) -> tuple[str, int, str] | None:
    if not isinstance(raw_match, str):
        return None
    match = re.fullmatch(r"(.+?):([0-9]+):(.*)", raw_match)
    if match is None:
        return None
    path, line_no_text, text = match.groups()
    return path, int(line_no_text), text


def render_replace_block_success(result: dict, *, status: str, tool_name: str) -> str:
    base = f"[{status}] {tool_name}: {result.get('summary', '')}"
    path = result.get("path")
    if isinstance(path, str) and path:
        base += f" ({path})"
    changed_start = result.get("changed_line_start")
    changed_end = result.get("changed_line_end")
    if isinstance(changed_start, int) and isinstance(changed_end, int):
        base += f" lines {changed_start}-{changed_end}"

    preview = result.get("preview")
    if isinstance(preview, str) and preview.strip():
        fenced_preview = render_fenced_output(
            content=preview,
            kind="result",
            source=f"tool.{tool_name}",
            potency="inert",
            path=path,
        )
        return f"{base}\npreview:\n{fenced_preview}"

    content = result.get("content")
    if isinstance(content, str) and content.strip():
        lines = content.splitlines()
        if len(lines) > 20:
            head = "\n".join(lines[:8])
            tail = "\n".join(lines[-8:])
            preview_content = f"{head}\n...\n{tail}"
        else:
            preview_content = content.strip()
        fenced_preview = render_fenced_output(
            content=preview_content,
            kind="result",
            source=f"tool.{tool_name}",
            potency="inert",
            path=path,
        )
        return f"{base}\npreview:\n{fenced_preview}"
    return base


def _format_status_header(result: dict, *, status: str, tool_name: str, detail: object) -> str:
    intention = result.get("intention")
    if not isinstance(intention, str) or not intention.strip():
        intention = result.get("intent")
    separator = "\n" if isinstance(detail, str) and detail.startswith(("```", "~~~")) else " "
    if isinstance(intention, str) and intention.strip():
        return f"[{status}] {tool_name} ({intention.strip()}):{separator}{detail}"
    return f"[{status}] {tool_name}:{separator}{detail}"


def render_default_success(result: dict, *, status: str, tool_name: str) -> str:
    summary = result.get("summary") or ""
    content = result.get("content")
    if isinstance(content, str):
        content = content.strip()
    if isinstance(content, str) and content and content != summary:
        if summary or "\n" in content:
            is_skill = tool_name in {"skill", "activate_skill"}
            fenced_content = render_fenced_output(
                content=content,
                kind="result",
                source=f"tool.{tool_name}",
                potency="inert",
                allow_spill=False if is_skill else None,
                spill=SpillRequest(max_line_width=0) if is_skill else None,
            )
            detail = f"{summary}\n{fenced_content}" if summary else fenced_content
        else:
            detail = content
    else:
        detail = summary or content or ""
    return _format_status_header(result, status=status, tool_name=tool_name, detail=detail)


def render_default_error(result: dict, *, status: str, tool_name: str) -> str:
    detail = result.get("error") or result.get("summary") or result.get("content") or ""
    if isinstance(detail, str):
        hint = _repair_hint_for_error(tool_name=tool_name, detail=detail)
        if hint:
            detail = f"{detail}\nnext valid shape:\n{hint}"
        if "\n" in detail:
            spill_mode = result.get("spill_mode")
            if not isinstance(spill_mode, str) or not spill_mode.strip():
                spill_mode = "diagnostic" if tool_name == "replace_block" else None
            detail = render_fenced_output(
                content=detail,
                kind="result",
                source=f"tool.{tool_name}",
                potency="inert",
                status="error",
                spill=SpillRequest(spill_mode=spill_mode),
            )
    return _format_status_header(result, status=status, tool_name=tool_name, detail=detail)


def _repair_hint_for_error(*, tool_name: str, detail: str) -> str | None:
    missing_match = re.search(r"missing (.+)$", detail)
    if detail.startswith("invalid arguments for tool ") and missing_match is not None:
        missing = [part.strip() for part in missing_match.group(1).split(",") if part.strip()]
        if missing:
            args_lines = [f"    {name}: <value>" for name in missing]
            return "\n".join(
                [
                    f"- operation: {tool_name}",
                    "  arguments:",
                    *args_lines,
                ]
            )

    if tool_name in {"exec", "shell"}:
        if "argv must be a non-empty list[str]" in detail or "must be a string or scalar" in detail:
            return (
                f"- operation: {tool_name}\n"
                "  arguments:\n"
                "    argv: [\"pwd\"]"
            )
        if "cwd must be a string" in detail:
            return (
                f"- operation: {tool_name}\n"
                "  arguments:\n"
                "    argv: [\"pwd\"]\n"
                "    cwd: \".\""
            )
    if tool_name == "shell_script":
        if "script must be a non-empty string" in detail:
            return (
                "- operation: shell_script\n"
                "  arguments:\n"
                "    script: |\n"
                "      pwd\n"
                "      ls -la"
            )
    if tool_name == "capability_help":
        if "topic must be a non-empty string" in detail:
            return (
                "- operation: capability_help\n"
                "  arguments:\n"
                "    topic: core"
            )
    if tool_name == "apply_patch":
        if "patch must be a non-empty string" in detail or "patch must start with" in detail:
            return (
                "- operation: apply_patch\n"
                "  arguments:\n"
                "    patch: |\n"
                "      *** Begin Patch\n"
                "      *** Update File: path/to/file.txt\n"
                "      @@\n"
                "      -old\n"
                "      +new\n"
                "      *** End Patch"
            )
    return None


RESULT_RENDERERS: dict[str, Callable[[dict], str]] = {
    "exec": lambda result: render_shell_result(
        result,
        status="OK" if result["ok"] else "ERROR",
        tool_name=result["tool_name"],
    ),
    "shell": lambda result: render_shell_result(
        result,
        status="OK" if result["ok"] else "ERROR",
        tool_name=result["tool_name"],
    ),
    "shell_script": lambda result: render_shell_result(
        result,
        status="OK" if result["ok"] else "ERROR",
        tool_name=result["tool_name"],
    ),
    "python_script": lambda result: render_shell_result(
        result,
        status="OK" if result["ok"] else "ERROR",
        tool_name=result["tool_name"],
    ),
    "powershell_script": lambda result: render_shell_result(
        result,
        status="OK" if result["ok"] else "ERROR",
        tool_name=result["tool_name"],
    ),
    "interpreter_script": lambda result: render_shell_result(
        result,
        status="OK" if result["ok"] else "ERROR",
        tool_name=result["tool_name"],
    ),
}

SUCCESS_RENDERERS: dict[str, Callable[[dict], str]] = {
    "read_file": lambda result: render_read_file_success(
        result,
        status="OK",
        tool_name=result["tool_name"],
    ),
    "search": lambda result: render_search_success(
        result,
        status="OK",
        tool_name=result["tool_name"],
    ),
    "get_structure": lambda result: (
        f"[OK] get_structure: {result.get('summary', '')}\n"
        + render_fenced_output(
            content="\n".join(
                f"{item['kind']}.{item['name']} ({item['start_line']}-{item['end_line']}) {item.get('path', '')}"
                for item in result.get("structure", [])
            ),
            kind="result",
            source="tool.get_structure",
            potency="inert",
        )
    ) if result.get("structure") else f"[OK] get_structure: {result.get('summary', '')}",
    "replace_range": lambda result: f"[OK] replace_range: {result.get('summary', '')}",
    "replace_block": lambda result: render_replace_block_success(
        result,
        status="OK",
        tool_name=result["tool_name"],
    ),
}


def shape_result_content(
    result: dict,
    *,
    single_turn_ephemeral: bool | None = None,
    ephemeral: bool | None = None,
    collect_spill_telemetry: bool = False,
) -> str:
    if single_turn_ephemeral is None:
        single_turn_ephemeral = ephemeral
    if single_turn_ephemeral is None and isinstance(result, dict):
        single_turn_ephemeral = result.get("single_turn_ephemeral", result.get("ephemeral"))

    captured = _SPILL_RESULTS.get()
    if not collect_spill_telemetry or captured is None or id(result) in captured:
        if single_turn_ephemeral is not None:
            with active_single_turn_ephemeral(bool(single_turn_ephemeral)):
                return _shape_result_content_body(result)
        return _shape_result_content_body(result)

    observations: list[dict] = []
    tool_name = str(result.get("tool_name") or "other")
    observation_token = _SPILL_OBSERVATIONS.set(observations)
    tool_token = _SPILL_TOOL_NAME.set(tool_name)
    try:
        if single_turn_ephemeral is not None:
            with active_single_turn_ephemeral(bool(single_turn_ephemeral)):
                rendered = _shape_result_content_body(result)
        else:
            rendered = _shape_result_content_body(result)
    finally:
        _SPILL_TOOL_NAME.reset(tool_token)
        _SPILL_OBSERVATIONS.reset(observation_token)

    telemetry = {"schema": "spill_observation.v0", "result_id": uuid4().hex, "coverage": "complete", "outputs": observations}
    if tool_name == "read_file" and result.get("ok") is True:
        read_block_id = _scratch_block_id(result.get("path"))
        if read_block_id is not None:
            telemetry["read_block_id"] = read_block_id
    captured[id(result)] = (result, telemetry)
    return rendered


def _scratch_block_id(path: object) -> str | None:
    if not isinstance(path, str) or not path:
        return None
    candidate = Path(path)
    try:
        if not candidate.resolve().is_relative_to(default_scratch_dir().resolve()):
            return None
    except OSError:
        return None
    match = re.fullmatch(r"ib_([a-zA-Z0-9_-]+)\.txt", candidate.name)
    return f"ib_{match.group(1)}" if match else None


def _warning_lines(result: dict) -> list[str]:
    return [f"[WARN] {warning}" for warning in normalize_warnings(result.get("warnings"))]


def _shape_result_content_body(result: dict) -> str:
    token = _RESULT_SPILL.set(SpillRequest.from_result(result))
    try:
        with _limits_report() as seen:
            rendered = _render_result(result)
    finally:
        _RESULT_SPILL.reset(token)
    extras = _warning_lines(result)
    if note := _limits_line(seen):
        extras.append(note)
    if extras:
        first, sep, rest = rendered.partition("\n")
        if "```" not in first:
            block = "\n".join(extras)
            return f"{first}\n{block}\n{rest}" if sep else f"{first}\n{block}"
    return rendered


def _render_result(result: dict) -> str:
    tool_name = result["tool_name"]
    if "grant_denial" in result:
        return render_shell_result(result, status="BLOCKED", tool_name=tool_name)
    direct_renderer = RESULT_RENDERERS.get(tool_name)
    if direct_renderer is not None:
        return direct_renderer(result)

    status = "OK" if result["ok"] else "ERROR"
    if not result["ok"]:
        if tool_name == "search":
            return render_search_error(result, status=status, tool_name=tool_name)
        return render_default_error(result, status=status, tool_name=tool_name)

    success_renderer = SUCCESS_RENDERERS.get(tool_name)
    if success_renderer is not None:
        return success_renderer(result)
    return render_default_success(result, status=status, tool_name=tool_name)
