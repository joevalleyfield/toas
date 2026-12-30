import pytest

from toas.config import (
    BackendManagedLocalPolicy,
    BackendPolicy,
    BackendStartupPolicy,
    EndpointCatalogEntry,
    EndpointModelObservation,
    GenerationPolicy,
    HealthTimingPolicy,
    LLMPolicy,
    OperatorConfig,
    RuntimePolicy,
    SessionPolicy,
    TargetCatalogEntry,
    TargetGenerationOverrides,
    apply_dotted_override,
    apply_overrides,
    config_from_discovered_paths,
    config_from_file,
    config_value_choices,
    discover_config_paths,
    flatten_config,
    parse_config_value,
    valid_config_keys,
)
from toas.config_overrides import _merge_named_target_maps, _target_map
from toas.config_parsing import _field_default_for_key
from toas.runtime.environment_policy import EnvironmentProfile, RuntimeEnvironmentBinding


def test_default_config_fields():
    config = OperatorConfig()
    assert config.extraction.yaml_position == "tail"
    assert config.extraction.loose_command_fallback is True
    assert config.extraction.user_shell is True
    assert config.extraction.operator_command is True
    assert config.extraction.shell_staging == "auto"
    assert config.extraction.projection_shape == "auto"
    assert config.generation.thinking_mode == "disabled"
    assert config.generation.thinking_budget_tokens == 0
    assert config.generation.max_tokens == 0
    assert config.generation.avoid_terms == ("tool", "tool-call", "function", "function-call")
    assert config.generation.max_retries == 0
    assert config.generation.retry_delay_s == 1.0
    assert config.generation.transport_mode == "chat_messages"
    assert config.llm.base_url == ""
    assert config.llm.model == ""
    assert config.llm.api_key_source == "env"
    assert config.llm.api_key_ref == "TOAS_LLM_API_KEY"
    assert config.llm.endpoints == ()
    assert config.runtime == RuntimePolicy()
    assert config.storage.hot_journal_limit_mb == 4
    assert config.shell.allowed_commands
    assert config.capability_advertisement.profile == "core"
    assert config.capability_advertisement.hidden_tools == ()
    assert config.prompt.ingress == "text-callable"
    assert config.prompt.output_profile == "intention-tail"
    assert config.session.bootstrap_prompt_ref == "session-start/templates/pragmatic-default_v2"
    assert config.session.continuation_name_format == "datetime-slug"
    assert config.session.turn_namespace_mode == "shared_dense"
    assert config.session.turn_user_namespace == "numeric"
    assert config.session.turn_assistant_namespace == "nato"
    assert config.tool_writes.newline_style == "auto"
    assert config.tool_writes.patch_atomic is True
    assert config.backend_startup == BackendStartupPolicy()
    assert config.backend == BackendPolicy()


def test_skill_advertisement_config_round_trip(tmp_path):
    pytest.importorskip("tomllib")
    from toas.runtime.policy_edges import serialize_operator_config_toml

    defaults = OperatorConfig()
    assert "skill_allowlist" not in serialize_operator_config_toml(defaults)
    config = apply_dotted_override(defaults, "capability_advertisement.skill_allowlist", "[]")
    config = apply_dotted_override(
        config, "capability_advertisement.skill_denylist", "workboard, code-review"
    )
    path = tmp_path / "toas.toml"
    path.write_text(serialize_operator_config_toml(config), encoding="utf-8")
    effective = flatten_config(config_from_file(path))

    assert effective["capability_advertisement.skill_allowlist"] == ()
    assert effective["capability_advertisement.skill_denylist"] == ("workboard", "code-review")
    with pytest.raises(ValueError, match="expected a list of skill names"):
        apply_overrides(defaults, {"capability_advertisement": {"skill_allowlist": "workboard"}})


def test_flatten_config_produces_dotted_keys():
    config = OperatorConfig()
    flat = flatten_config(config)
    assert flat["extraction.yaml_position"] == "tail"
    assert flat["extraction.loose_command_fallback"] is True
    assert flat["extraction.user_shell"] is True
    assert flat["extraction.operator_command"] is True
    assert flat["extraction.shell_staging"] == "auto"
    assert flat["extraction.projection_shape"] == "auto"
    assert flat["generation.thinking_mode"] == "disabled"
    assert flat["generation.thinking_budget_tokens"] == 0
    assert flat["generation.max_tokens"] == 0
    assert flat["generation.avoid_terms"] == ("tool", "tool-call", "function", "function-call")
    assert flat["generation.max_retries"] == 0
    assert flat["generation.retry_delay_s"] == 1.0
    assert flat["generation.transport_mode"] == "chat_messages"
    assert flat["llm.base_url"] == ""
    assert flat["llm.model"] == ""
    assert flat["llm.api_key_source"] == "env"
    assert flat["llm.api_key_ref"] == "TOAS_LLM_API_KEY"
    assert flat["llm.endpoints"] == ()
    assert flat["runtime.context_budget_mode"] == "balanced"
    assert flat["runtime.streaming_mode"] == "enabled"
    assert flat["runtime.async_runs"] == "enabled"
    assert flat["runtime.cancellation_mode"] == "enabled"
    assert flat["runtime.thinking_stream_mode"] == "disabled"
    assert flat["runtime.prompt_progress_mode"] == "disabled"
    assert flat["health_timing.profile"] == "default"
    assert flat["health_timing.idle_warning_ms"] is None
    assert flat["storage.hot_journal_limit_mb"] == 4
    assert "shell.allowed_commands" in flat
    assert flat["capability_advertisement.profile"] == "core"
    assert flat["capability_advertisement.hidden_tools"] == ()
    assert flat["prompt.ingress"] == "text-callable"
    assert flat["prompt.output_profile"] == "intention-tail"
    assert flat["tool_writes.newline_style"] == "auto"
    assert flat["tool_writes.patch_atomic"] is True
    assert flat["backend_startup.thinking_budget_tokens"] == 0
    assert flat["backend.mode"] == "external"
    assert flat["backend.managed_local"] == {
        "command": (),
        "cwd": "",
        "env": (),
        "health_url": "",
        "health_timeout_s": 15.0,
    }


def test_flatten_config_all_keys_dotted():
    flat = flatten_config(OperatorConfig())
    for key in flat:
        assert "." in key


def test_flatten_config_handles_non_mapping_top_level_values(monkeypatch):
    from toas import config as mod

    monkeypatch.setattr(mod, "asdict", lambda _cfg: {"section": {"k": 1}, "plain": 2})
    flat = flatten_config(OperatorConfig())
    assert flat["section.k"] == 1
    assert flat["plain"] == 2


def test_valid_config_keys_complete():
    keys = valid_config_keys()
    assert "extraction.yaml_position" in keys
    assert "extraction.loose_command_fallback" in keys
    assert "extraction.user_shell" in keys
    assert "extraction.operator_command" in keys
    assert "extraction.shell_staging" in keys
    assert "extraction.projection_shape" in keys
    assert "generation.thinking_mode" in keys
    assert "generation.thinking_budget_tokens" in keys
    assert "generation.max_tokens" in keys
    assert "generation.avoid_terms" in keys
    assert "generation.max_retries" in keys
    assert "generation.retry_delay_s" in keys
    assert "generation.transport_mode" in keys
    assert "llm.base_url" in keys
    assert "llm.model" in keys
    assert "llm.api_key_source" in keys
    assert "llm.api_key_ref" in keys
    assert "llm.endpoints" in keys
    assert "runtime.context_budget_mode" in keys
    assert "runtime.streaming_mode" in keys
    assert "runtime.async_runs" in keys
    assert "runtime.async_backend_mode" in keys
    assert "runtime.cancellation_mode" in keys
    assert "runtime.thinking_stream_mode" in keys
    assert "runtime.prompt_progress_mode" in keys
    assert "health_timing.profile" in keys
    assert "health_timing.idle_warning_ms" in keys
    assert "health_timing.first_frame_timeout_ms" in keys
    assert "health_timing.inter_frame_timeout_ms" in keys
    assert "health_timing.host_request_deadline_ms" in keys
    assert "health_timing.recovery_timeout_ms" in keys
    assert "shell.allowed_commands" in keys
    assert "shell.allowed" in keys
    assert "llm.target" in keys
    assert "capability_advertisement.profile" in keys
    assert "capability_advertisement.hidden_tools" in keys
    assert "prompt.mode" in keys
    assert "prompt.constraints" in keys
    assert "prompt.ingress" in keys
    assert "prompt.output_profile" in keys
    assert "tool_writes.newline_style" in keys
    assert "tool_writes.patch_atomic" in keys
    assert "backend_startup.thinking_budget_tokens" in keys
    assert "backend.mode" in keys
    assert "backend.managed_local" in keys


def test_parse_config_value_bool_true():
    for raw in ("true", "True", "1", "yes"):
        assert parse_config_value("extraction.user_shell", raw) is True


def test_parse_config_value_bool_false():
    for raw in ("false", "False", "0", "no"):
        assert parse_config_value("extraction.loose_command_fallback", raw) is False


def test_parse_config_value_bool_invalid():
    with pytest.raises(ValueError, match="expected bool"):
        parse_config_value("extraction.user_shell", "maybe")


def test_parse_config_value_string():
    result = parse_config_value("extraction.yaml_position", "any")
    assert result == "any"


def test_parse_config_value_extraction_shell_staging():
    assert parse_config_value("extraction.shell_staging", "manual") == "manual"
    with pytest.raises(ValueError, match="expected auto\\|manual"):
        parse_config_value("extraction.shell_staging", "bad")


def test_parse_config_value_extraction_projection_shape():
    assert parse_config_value("extraction.projection_shape", "auto") == "auto"
    assert parse_config_value("extraction.projection_shape", "yaml") == "yaml"
    assert parse_config_value("extraction.projection_shape", "shell") == "shell"
    with pytest.raises(ValueError, match="expected auto\\|yaml\\|shell"):
        parse_config_value("extraction.projection_shape", "bad")


def test_parse_config_value_generation_thinking_mode():
    assert parse_config_value("generation.thinking_mode", "enabled") == "enabled"


def test_parse_config_value_generation_avoid_terms():
    result = parse_config_value("generation.avoid_terms", "tool, function-call, local-action")
    assert result == ("tool", "function-call", "local-action")


def test_parse_config_value_generation_thinking_budget_tokens():
    assert parse_config_value("generation.thinking_budget_tokens", "128") == 128


def test_parse_config_value_generation_max_tokens():
    assert parse_config_value("generation.max_tokens", "4096") == 4096


def test_parse_config_value_generation_max_retries():
    assert parse_config_value("generation.max_retries", "2") == 2


def test_parse_config_value_generation_retry_delay_s():
    assert parse_config_value("generation.retry_delay_s", "0.5") == 0.5


def test_parse_config_value_storage_hot_journal_limit_mb():
    assert parse_config_value("storage.hot_journal_limit_mb", "4") == 4
    with pytest.raises(ValueError, match="expected >= 0"):
        parse_config_value("storage.hot_journal_limit_mb", "-1")


def test_parse_config_value_generation_transport_mode():
    assert parse_config_value("generation.transport_mode", "single_user_blob") == "single_user_blob"
    with pytest.raises(ValueError, match="expected chat_messages\\|single_user_blob"):
        parse_config_value("generation.transport_mode", "bad")


def test_parse_config_value_llm_api_key_source():
    assert parse_config_value("llm.api_key_source", "env") == "env"
    assert parse_config_value("llm.api_key_source", "keyring") == "keyring"
    with pytest.raises(ValueError, match="expected env\\|keyring"):
        parse_config_value("llm.api_key_source", "vault")


def test_parse_config_value_runtime_context_budget_mode():
    assert parse_config_value("runtime.context_budget_mode", "strict") == "strict"
    with pytest.raises(ValueError, match="expected balanced\\|strict"):
        parse_config_value("runtime.context_budget_mode", "tight")


def test_parse_health_timing_policy_values():
    assert parse_config_value("health_timing.profile", "patient") == "patient"
    assert parse_config_value("health_timing.idle_warning_ms", "12000") == 12000
    with pytest.raises(ValueError, match="expected default\\|interactive\\|patient"):
        parse_config_value("health_timing.profile", "slow")


def test_health_timing_policy_resolve_profile_then_overrides():
    policy = HealthTimingPolicy(profile="patient", inter_frame_timeout_ms=7_000)

    resolved = policy.resolve()

    assert resolved.first_frame_timeout_ms == 90_000
    assert resolved.inter_frame_timeout_ms == 7_000
    assert resolved.host_request_deadline_ms == 2_000


def test_parse_config_value_runtime_enabled_disabled_toggles():
    assert parse_config_value("runtime.streaming_mode", "enabled") == "enabled"
    assert parse_config_value("runtime.async_runs", "disabled") == "disabled"
    assert parse_config_value("runtime.thinking_stream_mode", "enabled") == "enabled"
    assert parse_config_value("runtime.prompt_progress_mode", "enabled") == "enabled"
    with pytest.raises(ValueError, match="expected enabled\\|disabled"):
        parse_config_value("runtime.cancellation_mode", "maybe")


def test_parse_config_value_shell_allowed_commands():
    assert parse_config_value("shell.allowed_commands", "echo,pwd,rg") == ("echo", "pwd", "rg")
    assert parse_config_value("shell.allowed_commands", "glob:python*,prefix:jj") == (
        "glob:python*",
        "prefix:jj",
    )
    assert parse_config_value("shell.allowed", "echo,pwd,rg") == ("echo", "pwd", "rg")
    with pytest.raises(ValueError, match="comma-separated non-empty"):
        parse_config_value("shell.allowed_commands", " , ")
    with pytest.raises(ValueError, match="comma-separated non-empty"):
        parse_config_value("shell.allowed", " , ")


def test_apply_overrides_with_shell_allowed_alias():
    from toas.config import ShellPolicy

    cfg = OperatorConfig()
    updated = apply_overrides(cfg, {"shell": {"allowed": ("cat", "grep")}})
    assert updated.shell.allowed_commands == ("cat", "grep")
    assert parse_config_value("shell.user_sections", "xtrace") == "xtrace"
    assert parse_config_value("shell.assistant_sections", "off") == "off"
    assert parse_config_value("shell.show_silent", "true") is True
    assert parse_config_value("shell.show_silent", "false") is False
    assert config_value_choices("shell.user_sections") == ("auto", "off", "xtrace")
    assert config_value_choices("shell.show_silent") == ("true", "false")
    with pytest.raises(ValueError, match="shell.user_sections"):
        ShellPolicy(user_sections="bad")
    with pytest.raises(ValueError, match="shell.show_silent"):
        ShellPolicy(show_silent="yes")  # type: ignore[arg-type]


def test_parse_config_value_shell_assistant_timeout_is_positive_int():
    assert parse_config_value("shell.assistant_timeout_s", "3600") == 3600
    with pytest.raises(ValueError, match="expected positive int"):
        parse_config_value("shell.assistant_timeout_s", "0")
    with pytest.raises(ValueError, match="expected positive int"):
        parse_config_value("shell.assistant_timeout_s", "forever")


def test_parse_config_value_capability_advertisement_profile():
    assert parse_config_value("capability_advertisement.profile", "debug") == "debug"
    with pytest.raises(ValueError, match="expected core\\|full\\|debug"):
        parse_config_value("capability_advertisement.profile", "nope")


def test_parse_config_value_capability_advertisement_hidden_tools():
    assert parse_config_value("capability_advertisement.hidden_tools", "echo_block,write_file") == (
        "echo_block",
        "write_file",
    )


def test_parse_config_value_prompt_mode_and_constraints():
    assert parse_config_value("prompt.mode", "mimic") == "mimic"
    with pytest.raises(ValueError, match="expected direct\\|mimic"):
        parse_config_value("prompt.mode", "bad")
    assert parse_config_value("prompt.constraints", "tools-guidance-core,no-chatty") == (
        "tools-guidance-core",
        "no-chatty",
    )
    assert parse_config_value("prompt.ingress", "none") == "none"
    assert parse_config_value("prompt.output_profile", "plain") == "plain"


def test_parse_config_value_tool_writes_newline_style():
    assert parse_config_value("tool_writes.newline_style", "auto") == "auto"
    assert parse_config_value("tool_writes.newline_style", "lf") == "lf"
    assert parse_config_value("tool_writes.newline_style", "crlf") == "crlf"
    with pytest.raises(ValueError, match="expected auto\\|lf\\|crlf"):
        parse_config_value("tool_writes.newline_style", "platform")


def test_parse_config_value_tool_writes_patch_atomic():
    assert parse_config_value("tool_writes.patch_atomic", "true") is True
    assert parse_config_value("tool_writes.patch_atomic", "false") is False
    with pytest.raises(ValueError, match="expected bool"):
        parse_config_value("tool_writes.patch_atomic", "maybe")


def test_parse_config_value_backend_startup_thinking_budget_tokens():
    assert parse_config_value("backend_startup.thinking_budget_tokens", "128") == 128


def test_discover_config_paths_order(tmp_path, monkeypatch):
    system = tmp_path / "system.toml"
    monkeypatch.setenv("TOAS_SYSTEM_CONFIG", str(system))
    home = tmp_path / "home"
    workdir = tmp_path / "workdir"
    expected = (
        system,
        home / ".config" / "toas" / "config.toml",
        home / ".toas.toml",
        workdir / ".toas" / "config.toml",
        workdir / "toas.toml",
    )
    assert discover_config_paths(workdir=workdir, home=home) == expected


def test_discover_system_config_uses_platform_location(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.delenv("TOAS_SYSTEM_CONFIG")
    monkeypatch.setattr("toas.config.sys.platform", "darwin")
    assert discover_config_paths(workdir=tmp_path)[0] == Path("/etc/toas/config.toml")
    monkeypatch.setattr("toas.config.sys.platform", "win32")
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path))
    assert discover_config_paths(workdir=tmp_path)[0] == tmp_path / "toas" / "config.toml"


def test_load_file_config_returns_empty_on_old_python(monkeypatch, tmp_path):
    from toas.config import load_file_config

    path = tmp_path / "toas.toml"
    path.write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr("toas.config.sys.version_info", (3, 10, 9))
    assert load_file_config(path) == {}


def test_config_from_discovered_paths_precedence(tmp_path):
    home = tmp_path / "home"
    workdir = tmp_path / "workdir"
    (home / ".config" / "toas").mkdir(parents=True)
    (workdir / ".toas").mkdir(parents=True)
    (home / ".config" / "toas" / "config.toml").write_text(
        '[llm]\nmodel = "global-primary"\n', encoding="utf-8"
    )
    (home / ".toas.toml").write_text('[llm]\nmodel = "global-fallback"\n', encoding="utf-8")
    (workdir / ".toas" / "config.toml").write_text(
        '[llm]\nmodel = "project-hidden"\n', encoding="utf-8"
    )
    (workdir / "toas.toml").write_text('[llm]\nmodel = "project-root"\n', encoding="utf-8")

    cfg = config_from_discovered_paths(workdir=workdir, home=home)
    assert cfg.llm.model == "project-root"


def test_discover_config_paths_includes_override_last(tmp_path, monkeypatch):
    system = tmp_path / "system.toml"
    override = tmp_path / "override.toml"
    monkeypatch.setenv("TOAS_SYSTEM_CONFIG", str(system))
    monkeypatch.setenv("TOAS_CONFIG_OVERRIDE", str(override))
    home = tmp_path / "home"
    workdir = tmp_path / "workdir"
    expected = (
        system,
        home / ".config" / "toas" / "config.toml",
        home / ".toas.toml",
        workdir / ".toas" / "config.toml",
        workdir / "toas.toml",
        override,
    )
    assert discover_config_paths(workdir=workdir, home=home) == expected


def test_config_from_discovered_paths_override_wins_over_user_and_workdir(tmp_path, monkeypatch):
    home = tmp_path / "home"
    workdir = tmp_path / "workdir"
    (home / ".config" / "toas").mkdir(parents=True)
    (workdir / ".toas").mkdir(parents=True)
    (home / ".config" / "toas" / "config.toml").write_text(
        '[llm]\ntarget = "qwen38"\nmodel = "user-model"\n', encoding="utf-8"
    )
    (workdir / "toas.toml").write_text(
        '[llm]\ntarget = "work-target"\nmodel = "project-root"\n', encoding="utf-8"
    )
    override = tmp_path / "override.toml"
    override.write_text('[llm]\ntarget = ""\nmodel = "override-model"\n', encoding="utf-8")
    monkeypatch.setenv("TOAS_CONFIG_OVERRIDE", str(override))

    cfg = config_from_discovered_paths(workdir=workdir, home=home)
    assert cfg.llm.target == ""
    assert cfg.llm.model == "override-model"


def test_config_override_blank_ignored_and_scoped_writers_accept_six_tuple(tmp_path, monkeypatch):
    from toas.runtime.scoped_config import resolve_scoped_config_path
    from toas.runtime.scoped_shell_config import write_scoped_shell_grants

    workdir = tmp_path / "workdir"
    workdir.mkdir()
    monkeypatch.setenv("TOAS_CONFIG_OVERRIDE", "   ")
    assert len(discover_config_paths(workdir=workdir, home=tmp_path)) == 5

    override = tmp_path / "override.toml"
    monkeypatch.setenv("TOAS_CONFIG_OVERRIDE", str(override))
    monkeypatch.chdir(workdir)
    assert (
        resolve_scoped_config_path("workspace", workdir=workdir)
        == (workdir / ".toas" / "config.toml").resolve()
    )
    written = write_scoped_shell_grants("workspace", "allow", ("echo",))
    assert written == (workdir / ".toas" / "config.toml").resolve()


def test_config_from_discovered_paths_uses_hidden_project_without_root(tmp_path):
    home = tmp_path / "home"
    workdir = tmp_path / "workdir"
    (workdir / ".toas").mkdir(parents=True)
    (workdir / ".toas" / "config.toml").write_text(
        '[runtime]\nstreaming_mode = "disabled"\n', encoding="utf-8"
    )
    cfg = config_from_discovered_paths(workdir=workdir, home=home)
    assert cfg.runtime.streaming_mode == "disabled"
    with pytest.raises(ValueError, match="expected >= 0"):
        parse_config_value("backend_startup.thinking_budget_tokens", "-1")


def test_parse_config_value_backend_mode():
    assert parse_config_value("backend.mode", "managed-local") == "managed-local"
    with pytest.raises(ValueError, match="expected external\\|managed-local"):
        parse_config_value("backend.mode", "managed")


def test_parse_config_value_runtime_async_backend_mode():
    assert parse_config_value("runtime.async_backend_mode", "local") == "local"
    assert parse_config_value("runtime.async_backend_mode", "rpc") == "rpc"
    with pytest.raises(ValueError, match="expected local\\|rpc"):
        parse_config_value("runtime.async_backend_mode", "daemon")


def test_config_value_choices_enum_and_bool_and_none():
    assert config_value_choices("extraction.user_shell") == ("true", "false")
    assert config_value_choices("tool_writes.newline_style") == ("auto", "lf", "crlf")
    assert config_value_choices("tool_writes.patch_atomic") == ("true", "false")
    assert config_value_choices("session.continuation_name_format") == (
        "datetime-slug",
        "datetime",
        "date-slug",
        "slug",
    )
    assert config_value_choices("session.telemetry_decorations") == (
        "off",
        "compact",
        "inline",
        "comment",
    )
    assert config_value_choices("session.turn_namespace_mode") == (
        "shared_dense",
        "role_partitioned",
        "shared",
        "role",
    )
    assert config_value_choices("session.turn_user_namespace") == ("numeric", "nato")
    assert config_value_choices("session.turn_assistant_namespace") == ("nato", "numeric")
    assert config_value_choices("session.restoration_compaction") == ("true", "false")
    assert config_value_choices("session.telemetry_token_estimator") is None
    assert SessionPolicy().telemetry_token_estimator == "adaptive"
    assert config_value_choices("generation.max_retries") is None
    assert config_value_choices("generation.max_tokens") is None


def test_config_value_choices_unknown_key():
    with pytest.raises(ValueError, match="unknown config key"):
        config_value_choices("extraction.nope")


def test_parse_and_apply_session_restoration_compactors():
    from toas.config import apply_dotted_override, parse_config_value

    assert parse_config_value("session.restoration_compaction", "false") is False
    assert parse_config_value(
        "session.restoration_compactors", '.rs=rg -n "fn |struct " {file}'
    ) == {"rs": 'rg -n "fn |struct " {file}'}
    assert parse_config_value(
        "session.restoration_compactors", '{"py": "", ".ts": "rg -n export {file}"}'
    ) == {
        "py": "",
        "ts": "rg -n export {file}",
    }
    with pytest.raises(ValueError, match="invalid JSON"):
        parse_config_value("session.restoration_compactors", "{bad")
    with pytest.raises(ValueError, match="non-empty extension"):
        parse_config_value("session.restoration_compactors", "=cat")
    with pytest.raises(ValueError, match="edit toas.toml"):
        parse_config_value("session.restoration_compactors", "[]")

    cfg = apply_dotted_override(
        OperatorConfig(), "session.restoration_compactors", '.rs=rg -n "fn " {file}'
    )
    assert cfg.session.restoration_compactors["rs"] == 'rg -n "fn " {file}'
    assert "py" in cfg.session.restoration_compactors


def test_config_value_choices_rejects_unknown_field_in_known_section():
    with pytest.raises(ValueError, match="unknown config key"):
        config_value_choices("extraction.nope_again")


def test_config_value_choices_rejects_unknown_section_key():
    with pytest.raises(ValueError, match="unknown config key"):
        config_value_choices("nope.anything")


def test_parse_config_value_unknown_key():
    with pytest.raises(ValueError, match="unknown config key"):
        parse_config_value("extraction.nonexistent", "x")


def test_parse_config_value_llm_models_is_removed():
    with pytest.raises(ValueError, match="unknown config key"):
        parse_config_value("llm.models", "alpha")


def test_parse_config_value_backend_managed_local_unsupported_for_set():
    with pytest.raises(ValueError, match="cannot be set via /config set"):
        parse_config_value("backend.managed_local", "x")


def test_parse_config_value_llm_backends_unsupported_for_set():
    with pytest.raises(ValueError, match="legacy input"):
        parse_config_value("llm.backends", "x")


def test_parse_config_value_llm_endpoints_supports_keyed_json():
    assert parse_config_value("llm.endpoints", '{"x": {"base_url": "http://x"}}') == {
        "x": {"base_url": "http://x"}
    }
    with pytest.raises(ValueError, match="JSON object keyed by endpoint ID"):
        parse_config_value("llm.endpoints", "[]")
    with pytest.raises(ValueError, match="invalid JSON"):
        parse_config_value("llm.endpoints", "{")


def test_parse_config_value_llm_targets_unsupported_for_set():
    with pytest.raises(ValueError, match="cannot be set via /config set"):
        parse_config_value("llm.targets", "x")


def test_apply_overrides_nested():
    config = OperatorConfig()
    updated = apply_overrides(config, {"extraction": {"yaml_position": "any"}})
    assert updated.extraction.yaml_position == "any"
    assert updated.extraction.user_shell is True


def test_apply_overrides_does_not_mutate_original():
    config = OperatorConfig()
    apply_overrides(config, {"extraction": {"user_shell": False}})
    assert config.extraction.user_shell is True


def test_apply_dotted_override_bool():
    config = OperatorConfig()
    updated = apply_dotted_override(config, "extraction.user_shell", "false")
    assert updated.extraction.user_shell is False
    assert updated.extraction.operator_command is True


def test_apply_dotted_override_string():
    config = OperatorConfig()
    updated = apply_dotted_override(config, "extraction.yaml_position", "any")
    assert updated.extraction.yaml_position == "any"


def test_apply_dotted_override_generation_avoid_terms():
    config = OperatorConfig()
    updated = apply_dotted_override(config, "generation.avoid_terms", "foo,bar")
    assert updated.generation.avoid_terms == ("foo", "bar")

    updated_shell = apply_dotted_override(config, "runtime.shell_runtime", "bash -c")
    assert updated_shell.runtime.shell_runtime == ("bash", "-c")


def test_apply_dotted_override_llm_base_url():
    config = OperatorConfig()
    updated = apply_dotted_override(config, "llm.base_url", "http://localhost:8080/v1")
    assert updated.llm.base_url == "http://localhost:8080/v1"


def test_apply_dotted_override_tool_writes_newline_style():
    config = OperatorConfig()
    updated = apply_dotted_override(config, "tool_writes.newline_style", "crlf")
    assert updated.tool_writes.newline_style == "crlf"


def test_apply_dotted_override_tool_writes_patch_atomic():
    config = OperatorConfig()
    updated = apply_dotted_override(config, "tool_writes.patch_atomic", "false")
    assert updated.tool_writes.patch_atomic is False


def test_apply_dotted_override_spill_settings():
    config = OperatorConfig()
    updated = apply_dotted_override(config, "spill.default_mode", "error_focus")
    assert updated.spill.default_mode == "error_focus"

    updated = apply_dotted_override(updated, "spill.threshold_lines", "150")
    assert updated.spill.threshold_lines == 150

    updated = apply_dotted_override(updated, "spill.elide_duplicates", "false")
    assert updated.spill.elide_duplicates is False

    with pytest.raises(ValueError, match="spill.profiles cannot be set via /config set"):
        apply_dotted_override(config, "spill.profiles", "{}")


def test_apply_overrides_spill_profiles_and_objects():
    from toas.config import SpillProfile

    config = OperatorConfig()
    prof = SpillProfile(mode="tail", head_lines=5, tail_lines=15)
    nested = {
        "spill": {
            "default_mode": "head_shuf_tail",
            "profiles": {
                "custom_obj": prof,
                "custom_dict": {
                    "mode": "head",
                    "head_lines": 20,
                    "tail_lines": 0,
                    "elide_duplicates": False,
                    "threshold_lines": 80,
                    "threshold_bytes": 8000,
                    "preview_lines": 20,
                },
            },
        }
    }
    updated = apply_overrides(config, nested)
    assert updated.spill.default_mode == "head_shuf_tail"
    assert updated.spill.profiles["custom_obj"].mode == "tail"
    assert updated.spill.profiles["custom_dict"].mode == "head"
    assert updated.spill.profiles["custom_dict"].elide_duplicates is False


def test_apply_dotted_override_unknown_key():
    config = OperatorConfig()
    with pytest.raises(ValueError, match="unknown config key"):
        apply_dotted_override(config, "extraction.bogus", "x")


def test_config_from_file_missing(tmp_path):
    result = config_from_file(tmp_path / "toas.toml")
    assert result == OperatorConfig()


def test_config_from_file_empty(tmp_path):
    p = tmp_path / "toas.toml"
    p.write_text("")
    result = config_from_file(p)
    assert result == OperatorConfig()


def test_config_from_file_with_overrides(tmp_path):
    import sys

    if sys.version_info < (3, 11):
        pytest.skip("tomllib requires Python 3.11+")
    p = tmp_path / "toas.toml"
    p.write_text(
        '[extraction]\nyaml_position = "any"\nuser_shell = false\n'
        '[generation]\nthinking_mode = "enabled"\nthinking_budget_tokens = 1024\nmax_tokens = 4096\navoid_terms = ["local-action"]\nmax_retries = 2\nretry_delay_s = 0.25\ntransport_mode = "single_user_blob"\n'
        '[llm]\nbase_url = "http://localhost:8080/v1"\nmodel = "test-model"\n'
        '[runtime]\ncontext_budget_mode = "strict"\nstreaming_mode = "disabled"\nasync_runs = "disabled"\nasync_backend_mode = "rpc"\ncancellation_mode = "enabled"\n'
        "[backend_startup]\nthinking_budget_tokens = 256\n"
        '[backend]\nmode = "managed-local"\n'
        '[backend.managed_local]\ncommand = ["python", "-m", "http.server", "8080"]\ncwd = "."\nhealth_url = "http://127.0.0.1:8080"\nhealth_timeout_s = 5.0\n'
        '[backend.managed_local.env]\nFOO = "bar"\n'
    )
    result = config_from_file(p)
    assert result.extraction.yaml_position == "any"
    assert result.extraction.user_shell is False
    assert result.extraction.operator_command is True
    assert result.generation == GenerationPolicy(
        thinking_mode="enabled",
        thinking_budget_tokens=1024,
        max_tokens=4096,
        avoid_terms=("local-action",),
        max_retries=2,
        retry_delay_s=0.25,
        transport_mode="single_user_blob",
    )
    assert result.llm.base_url == "http://localhost:8080/v1"
    assert result.llm.model == "test-model"
    assert result.runtime == RuntimePolicy(
        context_budget_mode="strict",
        streaming_mode="disabled",
        async_runs="disabled",
        async_backend_mode="rpc",
        cancellation_mode="enabled",
    )
    assert result.backend_startup.thinking_budget_tokens == 256
    assert result.backend == BackendPolicy(
        mode="managed-local",
        managed_local=BackendManagedLocalPolicy(
            command=("python", "-m", "http.server", "8080"),
            cwd=".",
            env=(("FOO", "bar"),),
            health_url="http://127.0.0.1:8080",
            health_timeout_s=5.0,
        ),
    )


def test_config_from_file_ignores_removed_llm_models_catalog(tmp_path):
    import sys

    if sys.version_info < (3, 11):
        pytest.skip("tomllib requires Python 3.11+")
    p = tmp_path / "toas.toml"
    p.write_text(
        "[llm]\n"
        'model = "fallback-model"\n'
        "[[llm.models]]\n"
        'id = "alpha"\n'
        'label = "Alpha"\n'
        'tags = ["fast", "local"]\n'
        'notes = "good for quick loops"\n'
        "[[llm.models]]\n"
        'id = "beta"\n'
    )

    result = config_from_file(p)

    assert result.llm.model == "fallback-model"
    assert result.llm.model == "fallback-model"
    assert not hasattr(result.llm, "models")


def test_config_from_file_with_llm_backends_catalog(tmp_path):
    import sys

    if sys.version_info < (3, 11):
        pytest.skip("tomllib requires Python 3.11+")
    p = tmp_path / "toas.toml"
    p.write_text(
        "[llm]\n"
        "[[llm.endpoints]]\n"
        'id = "local"\n'
        'base_url = "http://localhost:8080/v1"\n'
        'default_model = "qwen"\n'
        'models = ["qwen", "gemma"]\n'
        'model_observations = [{ id = "qwen", last_seen = "2026-09-07T11:00:00+00:00" }, "skip"]\n'
        'api_key_source = "env"\n'
        'api_key_ref = "TOAS_LLM_API_KEY"\n'
    )
    result = config_from_file(p)
    assert result.llm.endpoints == (
        EndpointCatalogEntry(
            id="local",
            base_url="http://localhost:8080/v1",
            default_model="qwen",
            models=("qwen", "gemma"),
            api_key_source="env",
            api_key_ref="TOAS_LLM_API_KEY",
            model_observations=(
                EndpointModelObservation(id="qwen", last_seen="2026-09-07T11:00:00+00:00"),
            ),
            tags=(),
            notes="",
        ),
    )


def test_config_from_file_reads_legacy_backend_model_as_default_model(tmp_path):
    import sys

    if sys.version_info < (3, 11):
        pytest.skip("tomllib requires Python 3.11+")
    p = tmp_path / "toas.toml"
    p.write_text(
        "[llm]\n"
        "[[llm.endpoints]]\n"
        'id = "legacy"\n'
        'base_url = "http://localhost:8080/v1"\n'
        'model = "legacy-default"\n'
    )

    result = config_from_file(p)

    assert result.llm.endpoints[0].default_model == "legacy-default"


def test_config_from_file_preserves_endpoint_provider_on_legacy_backend_catalog(tmp_path):
    import sys

    if sys.version_info < (3, 11):
        pytest.skip("tomllib requires Python 3.11+")
    p = tmp_path / "toas.toml"
    p.write_text(
        "[llm]\n"
        "[[llm.endpoints]]\n"
        'id = "gemini"\n'
        'base_url = "https://generativelanguage.googleapis.com"\n'
        'provider = "gemini-rest"\n'
    )

    result = config_from_file(p)

    assert result.llm.endpoints == (
        EndpointCatalogEntry(
            id="gemini",
            base_url="https://generativelanguage.googleapis.com",
            provider="gemini-rest",
        ),
    )
    assert result.llm.endpoints == result.llm.endpoints


def test_config_from_file_loads_named_target_with_sparse_generation_overrides(tmp_path):
    import sys

    if sys.version_info < (3, 11):
        pytest.skip("tomllib requires Python 3.11+")
    p = tmp_path / "toas.toml"
    p.write_text(
        "[llm]\n"
        "[llm.targets.local-qwen-high]\n"
        'endpoint = "local"\n'
        'model = "qwen3.6-26B"\n'
        'tags = ["local", "high"]\n'
        'generation = { thinking_mode = "enabled", thinking_budget_tokens = 1024 }\n'
    )

    result = config_from_file(p)

    assert result.llm.targets == (
        TargetCatalogEntry(
            id="local-qwen-high",
            endpoint="local",
            model="qwen3.6-26B",
            generation=TargetGenerationOverrides(
                thinking_mode="enabled", thinking_budget_tokens=1024
            ),
            tags=("local", "high"),
        ),
    )


def test_target_maps_shadow_by_id_across_config_layers():
    base = OperatorConfig(
        llm=LLMPolicy(
            targets=(
                TargetCatalogEntry(id="shared", endpoint="global", model="global-model"),
                TargetCatalogEntry(id="global-only", endpoint="global", model="g"),
            )
        )
    )

    result = apply_overrides(
        base,
        {
            "llm": {
                "targets": {
                    "shared": {"model": "project-model"},
                    "project-only": {"endpoint": "project", "model": "p"},
                }
            }
        },
    )

    assert result.llm.targets == (
        TargetCatalogEntry(id="shared", endpoint="global", model="project-model"),
        TargetCatalogEntry(id="global-only", endpoint="global", model="g"),
        TargetCatalogEntry(id="project-only", endpoint="project", model="p"),
    )


def test_target_map_unset_removes_named_target():
    base = OperatorConfig(
        llm=LLMPolicy(
            targets=(
                TargetCatalogEntry(id="keep", model="k"),
                TargetCatalogEntry(id="remove", model="r"),
            )
        )
    )

    result = apply_overrides(base, {"llm": {"targets": {"remove": {"__op__": "unset"}}}})

    assert result.llm.targets == (TargetCatalogEntry(id="keep", model="k"),)


def test_target_normalization_handles_malformed_maps_and_internal_lists():
    assert _target_map("not-a-map") == {}
    assert _merge_named_target_maps(("not-a-list",), {"new": {}}) == {"new": {}}
    assert _merge_named_target_maps({}, "not-a-map") == "not-a-map"
    assert _merge_named_target_maps(
        {"base": {"model": "m"}}, {"base": {"generation": {"max_tokens": 10}}}
    ) == {"base": {"model": "m", "generation": {"max_tokens": 10}}}

    result = apply_overrides(
        OperatorConfig(),
        {
            "llm": {
                "targets": {
                    "existing": {},
                    "mapped": {"generation": {"avoid_terms": ["x", "", "y"]}},
                    "bad-generation": {"generation": "skip"},
                    "": "skip",
                    "malformed": "skip",
                }
            }
        },
    )

    assert [target.id for target in result.llm.targets] == ["existing", "mapped", "bad-generation"]
    assert result.generation.thinking_budget_tokens == 0
    assert result.llm.targets[1].generation.avoid_terms == ("x", "y")
    assert result.llm.targets[2].generation == TargetGenerationOverrides()


def test_apply_overrides_normalizes_catalog_and_managed_local_values():
    base = OperatorConfig()
    result = apply_overrides(
        base,
        {
            "llm": {
                "models": [{"id": " m1 ", "tags": ["a", " ", "b"]}, {"id": ""}, "skip"],
                "backends": [
                    {
                        "id": " b1 ",
                        "base_url": " http://localhost ",
                        "model": " qwen ",
                        "models": ["m1", " "],
                        "api_key_source": "unknown",
                        "api_key_ref": "",
                        "tags": ["x", ""],
                    },
                    {"id": "", "base_url": "x"},
                    123,
                ],
            },
            "backend": {
                "managed_local": {"command": ["uv", "", "run"], "env": {"A": 1, " ": "skip"}}
            },
            "generation": {"avoid_terms": ["x", "y"]},
        },
    )
    assert result.generation.avoid_terms == ("x", "y")
    assert len(result.llm.endpoints) == 1
    assert result.llm.endpoints[0].id == "b1"
    assert result.llm.endpoints[0].base_url == "http://localhost"
    assert result.llm.endpoints[0].api_key_source == "env"
    assert result.llm.endpoints[0].api_key_ref == "TOAS_LLM_API_KEY"
    assert result.backend.managed_local.command == ("uv", "run")
    assert result.backend.managed_local.env == (("A", "1"),)


def test_apply_overrides_handles_entry_instances_and_env_list_shape():
    base = OperatorConfig()
    backend_entry = EndpointCatalogEntry(id="b2", base_url="http://x")
    result = apply_overrides(
        base,
        {
            "llm": {
                "backends": [
                    backend_entry,
                    {"id": "b3", "base_url": "http://y", "models": "not-a-list", "tags": "nope"},
                ],
            },
            "shell": {"allowed_commands": ["echo", "rg"]},
            "backend": {"managed_local": {"env": [("A", 1), ["B", 2], ("C",), "skip"]}},
        },
    )
    assert any(entry.id == "b2" for entry in result.llm.endpoints)
    b3 = next(entry for entry in result.llm.endpoints if entry.id == "b3")
    assert b3.models == ()
    assert b3.tags == ()
    assert result.shell.allowed_commands == ("echo", "rg")
    assert result.backend.managed_local.env == (("A", "1"), ("B", "2"))


def test_apply_overrides_parses_environment_profiles_and_bindings():
    profile = EnvironmentProfile(name="existing", variables=(("EXISTING", "yes"),))
    binding = RuntimeEnvironmentBinding(selector="family:python", profile="existing")
    result = apply_overrides(
        OperatorConfig(),
        {
            "shell": {
                "environment": {
                    "mode": "merge",
                    "profiles": [
                        profile,
                        {
                            "name": "msys",
                            "variables": [("MSYS", "yes"), ("PATH", "/msys")],
                            "path_prepend": ["/usr/bin"],
                        },
                        {"name": "mapping", "variables": {"MAPPING": "yes"}},
                        {"name": ""},
                        "skip",
                    ],
                    "bindings": [
                        binding,
                        {"selector": "family:bash", "profile": "msys", "mode": "replace"},
                        {"selector": "", "profile": "skip"},
                        "skip",
                    ],
                }
            }
        },
    )
    assert result.shell.environment.mode == "merge"
    assert result.shell.environment.profiles == (
        profile,
        EnvironmentProfile(
            name="msys", variables=(("MSYS", "yes"), ("PATH", "/msys")), path_prepend=("/usr/bin",)
        ),
        EnvironmentProfile(name="mapping", variables=(("MAPPING", "yes"),)),
    )
    assert result.shell.environment.bindings == (
        binding,
        RuntimeEnvironmentBinding(selector="family:bash", profile="msys", mode="replace"),
    )


def test_load_file_config_invalid_toml_returns_empty(tmp_path):
    from toas.config import load_file_config

    path = tmp_path / "toas.toml"
    path.write_text("[broken\n", encoding="utf-8")
    assert load_file_config(path) == {}


def test_load_file_config_with_diagnostics_captures_toml_decode_error(tmp_path):
    from toas.config import (
        config_from_discovered_paths_with_diagnostics,
        config_from_file_with_diagnostics,
        load_file_config_with_diagnostics,
    )

    path = tmp_path / "toas.toml"
    path.write_text("[session]\ntelemetry_decorations = compact\n", encoding="utf-8")

    data, diags = load_file_config_with_diagnostics(path)
    assert data == {}
    assert len(diags) == 1
    diag = diags[0]
    assert diag.path == path.resolve()
    assert diag.line == 2
    assert diag.column == 25
    assert "Invalid value" in diag.message
    assert "toas.toml (line 2, col 25): Invalid value" in diag.summary()
    assert "toas.toml:2:Invalid value" in diag.signature()

    cfg, file_diags = config_from_file_with_diagnostics(path)
    assert len(file_diags) == 1

    discovered_cfg, discovered_diags = config_from_discovered_paths_with_diagnostics(
        workdir=tmp_path, home=tmp_path
    )
    assert len(discovered_diags) == 1


def test_load_file_config_with_diagnostics_missing_and_valid_files(tmp_path):
    from toas.config import config_from_file_with_diagnostics, load_file_config_with_diagnostics

    missing_path = tmp_path / "nonexistent.toml"
    data, diags = load_file_config_with_diagnostics(missing_path)
    assert data == {}
    assert diags == ()
    cfg, file_diags = config_from_file_with_diagnostics(missing_path)
    assert file_diags == ()

    valid_path = tmp_path / "valid.toml"
    valid_path.write_text('[session]\ntelemetry_decorations = "compact"\n', encoding="utf-8")
    valid_data, valid_diags = load_file_config_with_diagnostics(valid_path)
    assert valid_data == {"session": {"telemetry_decorations": "compact"}}
    assert valid_diags == ()


def test_parse_config_value_generation_max_retries_rejects_negative_and_non_int():
    with pytest.raises(ValueError, match="expected >= 0"):
        parse_config_value("generation.max_retries", "-1")
    with pytest.raises(ValueError, match="expected int"):
        parse_config_value("generation.max_retries", "abc")


def test_parse_config_value_generation_retry_delay_rejects_negative_and_non_float():
    with pytest.raises(ValueError, match="expected >= 0"):
        parse_config_value("generation.retry_delay_s", "-0.1")
    with pytest.raises(ValueError, match="expected float"):
        parse_config_value("generation.retry_delay_s", "abc")


def test_field_default_for_key_rejects_unknown_section():
    with pytest.raises(ValueError, match="unknown config key"):
        _field_default_for_key("missing.key", operator_config_cls=OperatorConfig)


def test_field_default_for_key_rejects_unknown_field():
    with pytest.raises(ValueError, match="unknown config key"):
        _field_default_for_key("runtime.missing", operator_config_cls=OperatorConfig)


def test_default_diagnostics_policy():
    config = OperatorConfig()
    assert config.diagnostics.log_level == "WARNING"
    assert config.diagnostics.log_file is None


def test_apply_overrides_diagnostics():
    config = OperatorConfig()
    updated = apply_overrides(
        config, {"diagnostics": {"log_level": "DEBUG", "log_file": "/tmp/toas.log"}}
    )
    assert updated.diagnostics.log_level == "DEBUG"
    assert updated.diagnostics.log_file == "/tmp/toas.log"


def test_config_from_file_diagnostics(tmp_path):
    toml = tmp_path / "toas.toml"
    toml.write_text(
        '[diagnostics]\nlog_level = "DEBUG"\nlog_file = "/tmp/toas.log"\n', encoding="utf-8"
    )
    config = config_from_file(toml)
    assert config.diagnostics.log_level == "DEBUG"
    assert config.diagnostics.log_file == "/tmp/toas.log"


def test_diagnostics_keys_in_valid_keys():
    keys = valid_config_keys()
    assert "diagnostics.log_level" in keys
    assert "diagnostics.log_file" in keys


def test_flatten_config_includes_diagnostics():
    config = OperatorConfig()
    flat = flatten_config(config)
    assert flat["diagnostics.log_level"] == "WARNING"
    assert flat["diagnostics.log_file"] is None


def test_python_runtime_config_is_a_valid_argv_tuple():
    config = apply_dotted_override(OperatorConfig(), "runtime.python_runtime", "uv run python")

    assert config.runtime.python_runtime == ("uv", "run", "python")


def test_powershell_runtime_config_is_a_valid_argv_tuple():
    config = apply_dotted_override(
        OperatorConfig(), "runtime.powershell_runtime", "pwsh -NoProfile"
    )

    assert config.runtime.powershell_runtime == ("pwsh", "-NoProfile")


def test_spill_max_line_width_and_max_preview_bytes_config():
    config = OperatorConfig()
    assert config.spill.max_line_width == 0
    assert config.spill.max_preview_bytes == 4000
    assert "spill.max_line_width" in valid_config_keys()
    assert "spill.max_preview_bytes" in valid_config_keys()

    assert parse_config_value("spill.max_line_width", "600") == 600
    assert parse_config_value("spill.max_preview_bytes", "8000") == 8000

    with pytest.raises(ValueError, match="expected >= 0"):
        parse_config_value("spill.max_line_width", "-5")
    with pytest.raises(ValueError, match="expected >= 0"):
        parse_config_value("spill.max_preview_bytes", "-10")

    updated = apply_dotted_override(config, "spill.max_line_width", "500")
    assert updated.spill.max_line_width == 500
    updated2 = apply_dotted_override(updated, "spill.max_preview_bytes", "12000")
    assert updated2.spill.max_preview_bytes == 12000


def test_native_echo_requires_boolean_config():
    with pytest.raises(
        ValueError, match=r"capability_advertisement.native_echo: expected a boolean"
    ):
        apply_overrides(OperatorConfig(), {"capability_advertisement": {"native_echo": "false"}})


def test_native_tool_selection_round_trips(tmp_path):
    from toas.runtime.policy_edges import serialize_operator_config_toml

    defaults = OperatorConfig()
    assert "native_tools" not in serialize_operator_config_toml(defaults)
    config = apply_dotted_override(
        defaults, "capability_advertisement.native_tools", "read_file, echo"
    )
    assert config.capability_advertisement.native_tools == ("read_file", "echo")
    config = apply_dotted_override(config, "capability_advertisement.native_tools", "[]")
    path = tmp_path / "toas.toml"
    path.write_text(serialize_operator_config_toml(config), encoding="utf-8")
    assert config_from_file(path).capability_advertisement.native_tools == ()


@pytest.mark.parametrize("value", ["echo", [42]])
def test_native_tool_selection_requires_list_of_names(value):
    with pytest.raises(
        ValueError, match=r"capability_advertisement.native_tools: expected a list of tool names"
    ):
        apply_overrides(OperatorConfig(), {"capability_advertisement": {"native_tools": value}})


def test_advertisement_lane_choices():
    config = apply_dotted_override(OperatorConfig(), "capability_advertisement.lane", "native")
    assert config.capability_advertisement.lane == "native"
    with pytest.raises(ValueError, match=r"capability_advertisement.lane"):
        apply_overrides(OperatorConfig(), {"capability_advertisement": {"lane": "invalid"}})


def test_generation_cache_hints_config_and_toml_roundtrip(tmp_path):
    from toas.runtime.policy_edges import build_config_sources, serialize_operator_config_toml

    defaults = OperatorConfig()
    assert "generation.id_slot" in valid_config_keys()
    assert "generation.cache_prompt" in valid_config_keys()
    assert config_value_choices("generation.cache_prompt") == ("true", "false")
    default_toml = serialize_operator_config_toml(defaults)
    assert "id_slot" not in default_toml
    assert "cache_prompt" not in default_toml

    updated = apply_dotted_override(defaults, "generation.id_slot", "3")
    updated = apply_dotted_override(updated, "generation.cache_prompt", "true")
    assert updated.generation.id_slot == 3
    assert updated.generation.cache_prompt is True

    path = tmp_path / "toas.toml"
    path.write_text(serialize_operator_config_toml(updated), encoding="utf-8")
    reloaded = config_from_file(path)
    assert reloaded.generation.id_slot == 3
    assert reloaded.generation.cache_prompt is True

    cleared = apply_dotted_override(updated, "generation.id_slot", "unset")
    cleared = apply_dotted_override(cleared, "generation.cache_prompt", "none")
    assert cleared.generation.id_slot is None
    assert cleared.generation.cache_prompt is None

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TOAS_LLM_ID_SLOT", "2")
        mp.setenv("TOAS_LLM_CACHE_PROMPT", "false")
        sources = build_config_sources(
            file_nested={}, session_overrides={}, operator_config=defaults
        )
        assert sources["generation.id_slot"] == "env"
        assert sources["generation.cache_prompt"] == "env"


def test_workspace_readable_paths_defaults_and_exact_replacement(tmp_path):
    from toas.config import DEFAULT_READABLE_PATHS

    defaults = OperatorConfig()
    assert defaults.workspace.readable_paths == DEFAULT_READABLE_PATHS
    assert "~/.agents/skills" in defaults.workspace.readable_paths
    assert "workspace.readable_paths" in valid_config_keys()

    custom = apply_dotted_override(
        defaults, "workspace.readable_paths", "/opt/skills, ~/.local/skills"
    )
    assert custom.workspace.readable_paths == ("/opt/skills", "~/.local/skills")

    cleared = apply_dotted_override(defaults, "workspace.readable_paths", "[]")
    assert cleared.workspace.readable_paths == ()

    toml = tmp_path / "toas.toml"
    toml.write_text('[workspace]\nreadable_paths = ["/only/this/dir"]\n', encoding="utf-8")
    assert config_from_file(toml).workspace.readable_paths == ("/only/this/dir",)


def test_spill_bounded_profile_and_brake_defaults():
    from toas.config import SpillPolicy

    spill = OperatorConfig().spill
    bounded = spill.resolve_profile("bounded")
    assert (bounded.threshold_lines, bounded.threshold_bytes) == (500, 50_000)
    assert (spill.safety_brake_lines, spill.safety_brake_bytes) == (1000, 100_000)
    assert bounded.head_lines == spill.head_lines
    assert SpillPolicy().resolve_profile("raw").head_lines == 30


def test_spill_profiles_from_toml_keep_default_bounded_profile():
    updated = apply_overrides(
        OperatorConfig(), {"spill": {"profiles": {"mine": {"threshold_lines": 9}}}}
    )
    assert updated.spill.profiles["mine"].threshold_lines == 9
    assert updated.spill.profiles["bounded"].threshold_lines == 500
    updated = apply_overrides(
        OperatorConfig(), {"spill": {"profiles": {"bounded": {"threshold_lines": 9}}}}
    )
    assert updated.spill.resolve_profile("bounded").threshold_lines == 9
    assert updated.spill.resolve_profile("bounded").threshold_bytes == 50_000


@pytest.mark.parametrize("key", ["spill.safety_brake_lines", "spill.safety_brake_bytes"])
@pytest.mark.parametrize(
    ("raw", "ok"), [("250", True), ("0", False), ("-1", False), ("abc", False)]
)
def test_spill_safety_brake_keys_require_positive_ints(key, raw, ok):
    if ok:
        assert getattr(
            apply_dotted_override(OperatorConfig(), key, raw).spill, key.split(".")[1]
        ) == int(raw)
    else:
        with pytest.raises(ValueError):
            apply_dotted_override(OperatorConfig(), key, raw)


@pytest.mark.parametrize("bad", [0, -5, True, "10"])
def test_spill_policy_rejects_invalid_brake_values_from_toml(bad):
    with pytest.raises(ValueError, match="safety_brake_lines"):
        apply_overrides(OperatorConfig(), {"spill": {"safety_brake_lines": bad}})


def test_generation_validation_specs_match_dataclass_fields():
    from dataclasses import fields

    from toas.config_parsing import _GENERATION_FIELD_SPECS

    assert set(_GENERATION_FIELD_SPECS) == {f.name for f in fields(GenerationPolicy)}
    assert set(_GENERATION_FIELD_SPECS) == {f.name for f in fields(TargetGenerationOverrides)}


@pytest.mark.parametrize("scope", ["global", "endpoint", "target"])
def test_generation_rejects_unknown_keys_across_scopes(scope, tmp_path):
    if scope == "global":
        toml = '[generation]\nthining_mode = "enabled"\n'
        overlay = {"generation": {"thining_mode": "enabled"}}
    elif scope == "endpoint":
        toml = '[[llm.endpoints]]\nid = "ep1"\nbase_url = "http://x"\ngeneration = { thining_mode = "enabled" }\n'
        overlay = {
            "llm": {
                "endpoints": [
                    {"id": "ep1", "base_url": "http://x", "generation": {"thining_mode": "enabled"}}
                ]
            }
        }
    else:
        toml = '[llm.targets.t1]\nmodel = "m"\ngeneration = { thining_mode = "enabled" }\n'
        overlay = {
            "llm": {"targets": {"t1": {"model": "m", "generation": {"thining_mode": "enabled"}}}}
        }

    with pytest.raises(ValueError, match=r"unknown generation key: .*thining_mode"):
        apply_overrides(OperatorConfig(), overlay)

    path = tmp_path / "toas.toml"
    path.write_text(toml, encoding="utf-8")
    with pytest.raises(ValueError, match=r"unknown generation key: .*thining_mode"):
        config_from_file(path)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("thinking_mode", "bogus"),
        ("thinking_mode", 123),
        ("thinking_budget_tokens", -1),
        ("thinking_budget_tokens", True),
        ("thinking_budget_tokens", "100"),
        ("max_tokens", -5),
        ("max_tokens", False),
        ("avoid_terms", "tool"),
        ("avoid_terms", [123]),
        ("max_retries", -1),
        ("max_retries", True),
        ("retry_delay_s", -0.5),
        ("retry_delay_s", True),
        ("retry_delay_s", float("nan")),
        ("retry_delay_s", float("inf")),
        ("transport_mode", "bogus"),
        ("id_slot", -1),
        ("id_slot", True),
        ("id_slot", "3"),
        ("cache_prompt", "yes"),
        ("cache_prompt", 1),
        ("effort", "ultra"),
        ("effort", 5),
    ],
)
@pytest.mark.parametrize("scope", ["global", "endpoint", "target"])
def test_generation_rejects_invalid_values_across_scopes(scope, field, bad_value):
    if scope == "global":
        overlay = {"generation": {field: bad_value}}
    elif scope == "endpoint":
        overlay = {
            "llm": {
                "endpoints": [
                    {"id": "ep1", "base_url": "http://x", "generation": {field: bad_value}}
                ]
            }
        }
    else:
        overlay = {"llm": {"targets": {"t1": {"model": "m", "generation": {field: bad_value}}}}}

    with pytest.raises(ValueError, match=field):
        apply_overrides(OperatorConfig(), overlay)


def test_generation_global_rejects_non_dict_and_non_nullable_none():
    with pytest.raises(ValueError, match=r"generation: expected a table/mapping"):
        apply_overrides(OperatorConfig(), {"generation": "not-a-table"})

    for required_field in (
        "thinking_mode",
        "thinking_budget_tokens",
        "max_tokens",
        "avoid_terms",
        "max_retries",
        "retry_delay_s",
        "transport_mode",
        "effort",
    ):
        with pytest.raises(ValueError, match=required_field):
            apply_overrides(OperatorConfig(), {"generation": {required_field: None}})

    global_nullable = apply_overrides(
        OperatorConfig(),
        {"generation": {"id_slot": None, "cache_prompt": None, "retry_delay_s": 2}},
    )
    assert global_nullable.generation.id_slot is None
    assert global_nullable.generation.cache_prompt is None
    assert global_nullable.generation.retry_delay_s == 2.0
    assert isinstance(global_nullable.generation.retry_delay_s, float)

    target_sparse_none = apply_overrides(
        OperatorConfig(),
        {
            "llm": {
                "targets": {
                    "t1": {"model": "m", "generation": {"max_tokens": None, "effort": None}}
                }
            }
        },
    )
    assert target_sparse_none.llm.targets[0].generation == TargetGenerationOverrides()


@pytest.mark.parametrize("bad_delay", ["nan", "inf", "-0.1"])
def test_parse_config_value_generation_retry_delay_rejects_non_finite(bad_delay):
    with pytest.raises(ValueError, match="expected >= 0"):
        parse_config_value("generation.retry_delay_s", bad_delay)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("[llm]\neffort_mappings = false", "expected a table keyed by endpoint and model"),
        ("[llm.effort_mappings]\nep = false", "expected a table keyed by model"),
        ("[llm.effort_mappings.ep]\nm = false", "expected a table with path"),
        ('[llm.effort_mappings.ep.m]\npath = "messages"', "expected a provider field path"),
        (
            '[llm.effort_mappings.ep.m]\npath = "effort"\nvalues = {}',
            "specify values for a wire path",
        ),
        (
            '[llm.effort_mappings.ep.m]\npath = "effort"\nvalues = {off = []}',
            "expected a supported logical effort",
        ),
    ],
)
def test_invalid_effort_mapping_config(tmp_path, source, message):
    config = tmp_path / "toas.toml"
    config.write_text(source)
    with pytest.raises(ValueError, match=message):
        config_from_file(config)


def test_higher_config_layer_replaces_an_exact_effort_mapping():
    base = OperatorConfig()
    configured = apply_overrides(
        base,
        {
            "llm": {
                "effort_mappings": {
                    "local": {
                        "qwen": {
                            "path": "reasoning_effort",
                            "values": {"off": "off", "high": "high"},
                        },
                        "other": {"path": "reasoning_effort", "values": {"medium": "medium"}},
                    }
                }
            }
        },
    )
    for override in ({"path": ""}, {"path": "reasoning_effort", "values": {"high": True}}):
        merged = apply_overrides(
            configured, {"llm": {"effort_mappings": {"local": {"qwen": override}}}}
        )
        assert merged.llm.effort_mappings["local"]["qwen"].values == override.get("values", {})
        assert merged.llm.effort_mappings["local"]["other"].values == {"medium": "medium"}


def test_packaged_defaults_toml_matches_operator_config_defaults(tmp_path, monkeypatch):
    from toas.config_assets import default_asset_has_key, load_default_config_nested

    empty_dir = tmp_path / "empty_workdir"
    empty_home = tmp_path / "empty_home"
    empty_dir.mkdir()
    empty_home.mkdir()
    monkeypatch.setenv("TOAS_SYSTEM_CONFIG", str(tmp_path / "missing-system.toml"))
    monkeypatch.delenv("TOAS_CONFIG_OVERRIDE", raising=False)

    defaults_nested = load_default_config_nested()
    assert apply_overrides(OperatorConfig(), defaults_nested) == OperatorConfig()
    assert config_from_discovered_paths(workdir=empty_dir, home=empty_home) == OperatorConfig()
    assert default_asset_has_key(defaults_nested, "generation.thinking_mode")
    assert default_asset_has_key(defaults_nested, "shell.allowed")
    assert not default_asset_has_key(defaults_nested, "llm.base_url")
    assert not default_asset_has_key(defaults_nested, "generation.id_slot")
    assert not default_asset_has_key(defaults_nested, "health_timing.idle_warning_ms")


def test_environment_policy_composes_across_config_layers(tmp_path, monkeypatch):
    from toas.config import config_from_discovered_paths, discover_config_layers
    from toas.config_overrides import merge_config_updates
    from toas.runtime.environment_layers import (
        discover_environment_sources,
        merge_environment_policy_data,
        merge_shell_environment_dicts,
        parse_active_profile_names,
        parse_env_bindings,
        parse_env_profiles,
        record_environment_sources,
    )

    system_cfg = tmp_path / "system.toml"
    home = tmp_path / "home"
    user_cfg = home / ".config" / "toas" / "config.toml"
    workdir = tmp_path / "repo"
    ws_cfg = workdir / ".toas" / "config.toml"
    override_cfg = tmp_path / "override.toml"
    for path in (user_cfg, ws_cfg):
        path.parent.mkdir(parents=True, exist_ok=True)

    system_cfg.write_text(
        """
[shell.environment]
active = ["base"]

[[shell.environment.profiles]]
name = "base"
variables = { BASE_VAR = "sys", SHARED_VAR = "sys" }

[[shell.environment.profiles]]
name = "shared"
variables = { WHICH = "system" }

[[shell.environment.bindings]]
selector = "family:python"
profile = "base"
mode = "merge"
""",
        encoding="utf-8",
    )
    user_cfg.write_text(
        """
[shell.environment]
active = ["uv-cache", "shared"]

[[shell.environment.profiles]]
name = "uv-cache"
variables = { UV_CACHE_DIR = "/user/uv" }
path_append = ["/user/bin"]

[[shell.environment.profiles]]
name = "shared"
variables = { WHICH = "user" }

[[shell.environment.bindings]]
selector = "exact:/opt/tools/py"
profile = "uv-cache"
""",
        encoding="utf-8",
    )
    ws_cfg.write_text(
        """
[shell.environment]
active = ["boost", "shared"]

[[shell.environment.profiles]]
name = "boost"
variables = [["BOOST_ROOT", "/ws/boost"]]
path_prepend = ["/ws/boost/bin"]

[[shell.environment.bindings]]
selector = "family:python"
profile = "boost"
mode = "replace"
""",
        encoding="utf-8",
    )
    override_cfg.write_text(
        """
[shell.environment]
active = ["ov"]

[[shell.environment.profiles]]
name = "ov"
variables = { OV = "1" }
""",
        encoding="utf-8",
    )
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("TOAS_SYSTEM_CONFIG", str(system_cfg))
    monkeypatch.setenv("TOAS_CONFIG_OVERRIDE", str(override_cfg))

    layers = discover_config_layers(workdir=workdir, home=home)
    assert [scope for scope, _ in layers] == [
        "global",
        "user",
        "user",
        "workspace",
        "workspace",
        "override",
    ]

    cfg = config_from_discovered_paths(workdir=workdir, home=home)
    env_pol = cfg.shell.environment
    assert env_pol.active == ("base", "uv-cache", "boost", "shared", "ov")
    by_name = {p.name: p for p in env_pol.profiles}
    assert set(by_name) == {"base", "shared", "uv-cache", "boost", "ov"}
    assert by_name["shared"].variables == (("WHICH", "user"),)
    assert by_name["boost"].variables == (("BOOST_ROOT", "/ws/boost"),)
    assert by_name["boost"].path_prepend == ("/ws/boost/bin",)
    by_sel = {b.selector: b for b in env_pol.bindings}
    assert by_sel == {
        "family:python": RuntimeEnvironmentBinding("family:python", "boost", "replace"),
        "exact:/opt/tools/py": RuntimeEnvironmentBinding(
            "exact:/opt/tools/py", "uv-cache", "merge"
        ),
    }

    sources = discover_environment_sources(
        workdir=workdir,
        home=home,
        session_overrides={
            "shell": {"environment": {"active": ["sess"], "profiles": [{"name": "sess"}]}}
        },
    )
    assert sources["env.profile.shared"] == "user"
    assert sources["env.profile.boost"] == "workspace"
    assert sources["env.active.shared"] == "workspace"
    assert sources["env.binding.family:python"] == "workspace"
    assert sources["env.active.sess"] == "session"
    assert sources["env.active_path.sess"] == "session_override"

    merged_dict = merge_config_updates(
        {"shell": {"environment": {"active": ["a"], "profiles": [{"name": "a"}]}}},
        {"shell": {"environment": {"active": ["b"], "profiles": [{"name": "b"}]}}},
    )
    assert merged_dict["shell"]["environment"]["active"] == ["a", "b"]
    assert [p["name"] for p in merged_dict["shell"]["environment"]["profiles"]] == ["a", "b"]

    assert parse_env_profiles("invalid") == []
    assert parse_env_bindings("invalid") == []
    assert parse_active_profile_names("invalid") == ()
    assert parse_active_profile_names([" a ", "", "a", "b"]) == ("a", "b")
    assert merge_shell_environment_dicts({}, {"active": ["x"]})["active"] == ["x"]
    assert merge_environment_policy_data({}, "not-a-dict", classes={}).active == ()
    source_probe: dict[str, str] = {}
    record_environment_sources(source_probe, env_nested="not-a-mapping", scope="user", path="p")
    assert source_probe == {}
