from __future__ import annotations

from pathlib import Path

from toas.backend_policy import generation_policy_from_config
from toas.config import (
    EndpointCatalogEntry,
    GenerationPolicy,
    LLMPolicy,
    OperatorConfig,
    SessionPolicy,
    ShellPolicy,
    TargetCatalogEntry,
    TargetGenerationOverrides,
)
from toas.graph import message_lineage, read_log
from toas.llm import Settings
from toas.runtime.model_invocation_contracts import default_model_invocation_port
from toas.runtime.session_step_edges import persist_messages_and_llm_calls
from toas.runtime.step_generation_cli_edges import build_step_cli_deps
from toas.runtime.step_generation_runtime import GenerationRunner
from toas.runtime.step_runtime import run_step


def _make_target_config(
    *, effort: str = "unset", target_effort: str | None = None
) -> OperatorConfig:
    return OperatorConfig(
        shell=ShellPolicy(allowed_commands=("sh", "printenv", "echo")),
        generation=GenerationPolicy(effort=effort),
        session=SessionPolicy(telemetry_decorations="compact"),
        llm=LLMPolicy(
            target="local-qwen",
            endpoints=(
                EndpointCatalogEntry(
                    id="local-ep",
                    base_url="http://127.0.0.1:8081/v1",
                    default_model="qwen4-35b-a3b",
                    provider="openai",
                ),
            ),
            targets=(
                TargetCatalogEntry(
                    id="local-qwen",
                    endpoint="local-ep",
                    model="qwen4-35b-a3b",
                    generation=TargetGenerationOverrides(effort=target_effort),
                ),
            ),
        ),
    )


def _generate_and_persist(
    *,
    events_path: Path,
    working: list[dict],
    config: OperatorConfig,
    assistant_content: str,
    response_model: str = "Qwen 4 A3B Q8_K_XL",
) -> dict:
    deps = build_step_cli_deps()
    base_port = default_model_invocation_port()
    port = type(base_port)(
        generate=lambda *_args, **_kwargs: {
            "role": "assistant",
            "content": assistant_content,
            "response": {"model": response_model, "duration_ms": 42},
        },
        classify_error=base_port.classify_error,
        model_name=base_port.model_name,
        transient_error=base_port.transient_error,
        permanent_error=base_port.permanent_error,
        stream_presenter=base_port.stream_presenter,
        write_audit=base_port.write_audit,
    )
    runtime = GenerationRunner(
        deps=deps,
        events_path=events_path,
        operator_config=config,
        base_settings=Settings(
            llm_base_url="http://127.0.0.1:8080/v1",
            llm_api_key="test-key",
            llm_model="fallback-model",
        ),
        settings_sources={
            "model": "config_file",
            "endpoint": "config_file",
            "api_key": "env",
            "transport": "default",
        },
        policy=generation_policy_from_config(config),
        stream_state={},
        invocation_port=port,
    )
    generated = runtime.generate(working)
    materialized = persist_messages_and_llm_calls(events_path, [generated])
    return materialized[0]


def test_llm_call_records_call_time_provenance_and_child_shell_sees_head_id(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    session_path = tmp_path / ".toas" / "session-prov.md"
    session_path.parent.mkdir(parents=True, exist_ok=True)
    config = _make_target_config(effort="medium")

    user_nodes = persist_messages_and_llm_calls(
        events_path,
        [{"role": "user", "content": "Print provenance env.", "turn_id": "alpha"}],
    )
    assistant_content = (
        "Checking env:\n\n"
        "```yaml\n"
        "operation: shell\n"
        "arguments:\n"
        "  argv:\n"
        "    - sh\n"
        "    - -c\n"
        '    - \'printf "%s\\n%s\\n%s\\n%s\\n" "$TOAS_HEAD_MESSAGE_ID" "$TOAS_SESSION_PATH" "$TOAS_EVENTS_PATH" "$TOAS_TURN_ID"\'\n'
        "intent: inspect provenance env\n"
        "```"
    )
    assistant_msg = _generate_and_persist(
        events_path=events_path,
        working=user_nodes,
        config=config,
        assistant_content=assistant_content,
    )

    events = read_log(str(events_path))
    llm_calls = [e["payload"] for e in events if e.get("kind") == "llm_call"]
    assert len(llm_calls) == 1
    assert llm_calls[0]["message_id"] == assistant_msg["id"]
    assert llm_calls[0]["requested_model"] == "qwen4-35b-a3b"
    assert llm_calls[0]["response_model"] == "Qwen 4 A3B Q8_K_XL"
    assert llm_calls[0]["effort"] == "medium"
    assert llm_calls[0]["target"] == "local-qwen"
    assert llm_calls[0]["endpoint_id"] == "local-ep"
    assert llm_calls[0]["endpoint_base_url"] == "http://127.0.0.1:8081/v1"
    assert llm_calls[0]["api_protocol"] == "openai"
    assert "provider" not in llm_calls[0]

    transcript = (
        f"## TOAS:USER\n\nPrint provenance env.\n\n## TOAS:ASSISTANT\n\n{assistant_content}\n"
    )
    session_path.write_text(transcript, encoding="utf-8")

    # 1. Direct assistant frontier execution
    lineage = message_lineage(events, head_id=assistant_msg["id"])
    _all_nodes, consequences = run_step(
        transcript=transcript,
        log=lineage,
        command_cwd=str(tmp_path),
        workspace_roots=[str(tmp_path)],
        config=config,
        file_config=config,
        events=events,
        session_path=session_path,
        events_path=events_path,
    )
    lines = consequences[0]["payload"]["stdout"].splitlines()
    assert lines == [
        assistant_msg["id"],
        str(session_path.absolute()),
        str(events_path.absolute()),
        assistant_msg["turn_id"],
    ]

    # 2. User /run approving the assistant's plan still exports the persisted assistant head ID
    run_transcript = f"{transcript}\n## TOAS:USER\n\n/run\n"
    _all_run, run_consequences = run_step(
        transcript=run_transcript,
        log=lineage,
        command_cwd=str(tmp_path),
        workspace_roots=[str(tmp_path)],
        config=config,
        file_config=config,
        events=events,
        session_path=session_path,
        events_path=events_path,
    )
    run_lines = run_consequences[0]["payload"]["stdout"].splitlines()
    assert run_lines == [
        assistant_msg["id"],
        str(session_path.absolute()),
        str(events_path.absolute()),
        assistant_msg["turn_id"],
    ]


def test_provenance_env_isolated_across_branches_and_respects_replace_policy(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    session_a = tmp_path / ".toas" / "session-a.md"
    session_b = tmp_path / ".toas" / "session-b.md"
    session_a.parent.mkdir(parents=True, exist_ok=True)
    config = _make_target_config(effort="unset")

    cmd_yaml = (
        "```yaml\n"
        "operation: shell\n"
        "arguments:\n"
        "  argv:\n"
        "    - sh\n"
        "    - -c\n"
        '    - \'printf "%s\\n%s\\n" "$TOAS_HEAD_MESSAGE_ID" "$TOAS_SESSION_PATH"\'\n'
        "intent: inspect branch env\n"
        "```"
    )
    user_a = persist_messages_and_llm_calls(events_path, [{"role": "user", "content": "Branch A"}])
    asst_a = _generate_and_persist(
        events_path=events_path, working=user_a, config=config, assistant_content=f"A\n\n{cmd_yaml}"
    )
    user_b = persist_messages_and_llm_calls(
        events_path, [{"role": "user", "content": "Branch B", "parent": "n0"}]
    )
    asst_b = _generate_and_persist(
        events_path=events_path, working=user_b, config=config, assistant_content=f"B\n\n{cmd_yaml}"
    )

    events = read_log(str(events_path))
    # Unset effort must not be written to llm_call payload
    llm_calls = [e["payload"] for e in events if e.get("kind") == "llm_call"]
    assert all("effort" not in call for call in llm_calls)

    transcript_a = f"## TOAS:USER\n\nBranch A\n\n## TOAS:ASSISTANT\n\nA\n\n{cmd_yaml}\n"
    transcript_b = f"## TOAS:USER\n\nBranch B\n\n## TOAS:ASSISTANT\n\nB\n\n{cmd_yaml}\n"
    lineage_a = message_lineage(events, head_id=asst_a["id"])
    lineage_b = message_lineage(events, head_id=asst_b["id"])
    _, cons_a = run_step(
        transcript=transcript_a,
        log=lineage_a,
        command_cwd=str(tmp_path),
        workspace_roots=[str(tmp_path)],
        config=config,
        file_config=config,
        events=events,
        session_path=session_a,
    )
    _, cons_b = run_step(
        transcript=transcript_b,
        log=lineage_b,
        command_cwd=str(tmp_path),
        workspace_roots=[str(tmp_path)],
        config=config,
        file_config=config,
        events=events,
        session_path=session_b,
    )
    seen_a = cons_a[0]["payload"]["stdout"].splitlines()
    seen_b = cons_b[0]["payload"]["stdout"].splitlines()
    assert seen_a == [asst_a["id"], str(session_a.absolute())]
    assert seen_b == [asst_b["id"], str(session_b.absolute())]
    assert seen_a[0] != seen_b[0]

    # Explicit environment_policy replace mode clears inherited provenance env
    from toas.config import config_from_discovered_paths

    (tmp_path / ".toas" / "config.toml").write_text(
        '[shell]\nallowed_commands = ["sh"]\n'
        '[shell.environment]\nmode = "replace"\n'
        '[[shell.environment.profiles]]\nname = "clean"\nvariables = { PATH = "/usr/bin:/bin" }\n'
        '[[shell.environment.bindings]]\nselector = "family:sh"\nprofile = "clean"\nmode = "replace"\n',
        encoding="utf-8",
    )
    clean_config = config_from_discovered_paths(workdir=tmp_path)
    _, cons_clean = run_step(
        transcript=transcript_a,
        log=lineage_a,
        command_cwd=str(tmp_path),
        workspace_roots=[str(tmp_path)],
        config=clean_config,
        file_config=clean_config,
        events=events,
        session_path=session_a,
    )
    assert cons_clean[0]["payload"]["stdout"] == ""
