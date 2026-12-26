import json
from pathlib import Path
from typing import Any

from .cli_session_commands import run_step as run_session_step
from .cli_session_views import (
    run_history as run_session_views_history,
)
from .cli_surface_commands import (
    run_heads as run_surface_heads,
)
from .cli_surface_commands import (
    run_llm_input as run_surface_llm_input,
)
from .cli_surface_commands import (
    run_prompt as run_surface_prompt,
)
from .cli_surface_commands import (
    run_prompts as run_surface_prompts,
)
from .cli_surface_commands import (
    run_skill as run_surface_skill,
)
from .cli_surface_commands import (
    run_skill_specialize as run_surface_skill_specialize,
)
from .cli_surface_commands import (
    run_skills as run_surface_skills,
)
from .cli_surface_commands import (
    run_transcript as run_surface_transcript,
)
from .config import OperatorConfig
from .llm import Settings
from .operator_api import (
    ancestry_lines as operator_ancestry_lines,
)
from .operator_api import (
    diff_lines as operator_diff_lines,
)
from .operator_api import (
    heads_lines as operator_heads_lines,
)
from .operator_api import (
    history_lines as operator_history_lines,
)
from .operator_api import (
    index_rebuild_message as operator_index_rebuild_message,
)
from .operator_api import (
    llm_input_messages as operator_llm_input_messages,
)
from .operator_api import (
    prompt_list_lines as operator_prompt_list_lines,
)
from .operator_api import (
    prompt_text as operator_prompt_text,
)
from .operator_api import (
    session_path_text as operator_session_path_text,
)
from .operator_api import (
    skill_specialize as operator_skill_specialize,
)
from .operator_api import (
    skill_text as operator_skill_text,
)
from .operator_api import (
    skills_list_lines as operator_skills_list_lines,
)
from .operator_api import (
    transcript_text as operator_transcript_text,
)
from .runtime.policy_edges import (
    RUNTIME_SECRETS as _RUNTIME_SECRETS,
)
from .runtime.policy_edges import (
    build_config_sources as _policy_build_config_sources,
)
from .runtime.policy_edges import (
    has_nested_key as _has_nested_key,  # noqa: F401
)
from .runtime.policy_edges import (
    settings_for_runtime as _policy_settings_for_runtime,
)
from .runtime.presentation_edges import (
    render_output_with_newline_style as _render_output_with_newline_style,
)
from .runtime.rendering_edges import (
    apply_newline_style as _apply_newline_style,
)
from .runtime.rendering_edges import (
    render_llm_input_blocks as _render_llm_input_blocks,
)
from .runtime.rendering_edges import (
    render_transcript_blocks as _render_transcript_blocks,
)
from .runtime.request_ops import (  # noqa: F401
    _ensure_file,
    resolve_events_path,
    resolve_session_path,
)
from .runtime.session_file_edges import SavedTranscript
from .runtime.session_rotation import continue_session as continue_runtime_session


def _settings_for_runtime(
    operator_config: OperatorConfig, *, session_overrides: dict | None = None
) -> tuple[Settings, dict[str, str]]:
    return _policy_settings_for_runtime(
        operator_config, session_overrides=session_overrides, runtime_secrets=_RUNTIME_SECRETS
    )


def _build_config_sources(
    *,
    file_nested: dict,
    session_overrides: dict,
    operator_config: OperatorConfig,
    file_key_sources: dict[str, str] | None = None,
    legacy_config_paths: tuple[str, ...] | None = None,
    policy_sources: dict[str, dict[str, Any]] | None = None,
    config_diagnostics: tuple[Any, ...] | None = None,
) -> dict[str, str]:
    return _policy_build_config_sources(
        file_nested=file_nested,
        session_overrides=session_overrides,
        operator_config=operator_config,
        file_key_sources=file_key_sources,
        legacy_config_paths=legacy_config_paths,
        policy_sources=policy_sources,
        config_diagnostics=config_diagnostics,
    )


def _print_blocks_with_newline(content: list[dict], newline: str) -> None:
    rendered = _render_output_with_newline_style(
        rendered=_render_transcript_blocks(content),
        newline=newline,
        apply_newline_style_fn=_apply_newline_style,
    )
    if rendered:
        print(rendered, end="")


def _print_llm_input_blocks_with_newline(content: list[dict], newline: str) -> None:
    rendered = _render_output_with_newline_style(
        rendered=_render_llm_input_blocks(content),
        newline=newline,
        apply_newline_style_fn=_apply_newline_style,
    )
    if rendered:
        print(rendered, end="")


def run_step(**kwargs) -> None:
    run_session_step(**kwargs)


def run_session_continue(
    *,
    predecessor_path: str | SavedTranscript | None = None,
    accepted_name: str | None = None,
    ignore_preceding_graph: bool = False,
    exclude_tail: bool = False,
    handoff_id: str | None = None,
) -> None:
    kwargs: dict[str, object] = {
        "workdir": Path.cwd(),
        "predecessor_path": predecessor_path,
        "accepted_name": accepted_name,
    }
    if ignore_preceding_graph:
        kwargs["ignore_preceding_graph"] = True
    if exclude_tail:
        kwargs["exclude_tail"] = True
    if handoff_id is not None:
        kwargs["handoff_id"] = handoff_id
    result = continue_runtime_session(**kwargs)  # type: ignore[arg-type]
    print(json.dumps(result, ensure_ascii=False))


def run_heads(source_tokens: list[str] | None = None) -> None:
    run_surface_heads(
        ensure_file=_ensure_file,
        resolve_events_path=resolve_events_path,
        operator_heads_lines=operator_heads_lines,
        source_tokens=source_tokens,
    )


def run_history(
    limit: int = 10,
    source_tokens: list[str] | None = None,
    anchor_id: str | None = None,
) -> None:
    run_session_views_history(
        ensure_file=_ensure_file,
        resolve_events_path=resolve_events_path,
        operator_history_lines=operator_history_lines,
        limit=limit,
        source_tokens=source_tokens,
        anchor_id=anchor_id,
    )


def run_transcript(
    head_id: str | None = None,
    source_tokens: list[str] | None = None,
    snapshots: str | None = None,
    diffs: str | None = None,
    projection: str | None = None,
    record: bool = False,
    attempt: str | None = None,
) -> None:
    run_surface_transcript(
        ensure_file=_ensure_file,
        resolve_events_path=resolve_events_path,
        operator_transcript_text=operator_transcript_text,
        head_id=head_id,
        source_tokens=source_tokens,
        snapshots=snapshots,
        diffs=diffs,
        projection=projection,
        record=record,
        attempt=attempt,
    )


def run_llm_input(
    head_id: str | None = None,
    source_tokens: list[str] | None = None,
    envelope: bool = False,
) -> None:
    run_surface_llm_input(
        resolve_events_path=resolve_events_path,
        operator_llm_input_messages=operator_llm_input_messages,
        print_blocks_with_newline=_print_llm_input_blocks_with_newline,
        head_id=head_id,
        source_tokens=source_tokens,
        envelope=envelope,
    )


def run_prompt(ref: str, mode: str = "direct", constraints: list[str] | None = None) -> None:
    run_surface_prompt(
        ensure_file=_ensure_file,
        resolve_events_path=resolve_events_path,
        operator_prompt_text=operator_prompt_text,
        ref=ref,
        mode=mode,
        constraints=constraints,
    )


def run_prompts(prefix: str | None = None) -> None:
    run_surface_prompts(
        operator_prompt_list_lines=operator_prompt_list_lines,
        prefix=prefix,
    )


def run_skill(name: str) -> None:
    run_surface_skill(
        operator_skill_text=operator_skill_text,
        name=name,
    )


def run_skill_specialize(name: str) -> None:
    run_surface_skill_specialize(
        operator_skill_specialize=operator_skill_specialize,
        name=name,
    )


def run_skills(filter_text: str | None = None) -> None:
    run_surface_skills(
        operator_skills_list_lines=operator_skills_list_lines,
        filter_text=filter_text,
    )


def run_session_path() -> None:
    _ensure_file(resolve_events_path())
    out = operator_session_path_text(events_path=resolve_events_path())
    print(out.path)


def run_diff(head_a: str, head_b: str, *, full: bool = False) -> None:
    _ensure_file(resolve_events_path())
    out = operator_diff_lines(
        events_path=resolve_events_path(), head_a=head_a, head_b=head_b, full=full
    )
    for line in out.lines:
        print(line)


def run_ancestry(message_id: str, *, depth: int | None = None, full: bool = False) -> None:
    _ensure_file(resolve_events_path())
    out = operator_ancestry_lines(
        events_path=resolve_events_path(), message_id=message_id, depth=depth, full=full
    )
    for line in out.lines:
        print(line)


def run_index_rebuild() -> None:
    events_path = resolve_events_path()
    _ensure_file(events_path)
    out = operator_index_rebuild_message(events_path=events_path)
    print(out.message)
