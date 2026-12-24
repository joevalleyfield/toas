from contextlib import redirect_stdout
from io import StringIO

import pytest

from toas.cli_session_commands import run_step
from toas.config import OperatorConfig, apply_overrides, config_from_file
from toas.config_overrides import merge_config_updates
from toas.runtime.policy_edges import serialize_operator_config_toml


def test_keyed_overlay_preserves_routes_and_legacy_snapshot_semantics(tmp_path):
    baseline = apply_overrides(
        OperatorConfig(),
        {
            "llm": {
                "endpoints": [
                    {
                        "id": "first",
                        "base_url": "http://first/v1",
                        "generation": {"max_tokens": 42},
                    },
                    {"id": "second", "base_url": "http://second/v1"},
                ]
            }
        },
    )
    overlay = {"llm": {"endpoints": {"first": {"generation": {"effort": "low"}}}}}
    config = apply_overrides(baseline, overlay)
    first, second = config.llm.endpoints
    assert first.generation.max_tokens == 42
    assert first.generation.effort == "low"
    assert second.id == "second"
    rendered = serialize_operator_config_toml(config)
    assert "[llm.endpoints.first]" in rendered
    path = tmp_path / "toas.toml"
    path.write_text(rendered, encoding="utf-8")
    assert config_from_file(path).llm.endpoints == config.llm.endpoints

    snapshot = {"llm": {"endpoints": [{"id": "first", "base_url": "http://snapshot/v1"}]}}
    merged = merge_config_updates(snapshot, overlay)
    assert apply_overrides(baseline, merged).llm.endpoints[0].base_url == "http://snapshot/v1"
    assert [entry.id for entry in apply_overrides(baseline, merged).llm.endpoints] == ["first"]
    from toas.config_overrides import delete_config_override

    direct_unset = delete_config_override(snapshot, "llm.endpoints.first.base_url")
    assert apply_overrides(baseline, direct_unset).llm.endpoints[0].base_url == "http://first/v1"

    removed = {"llm": {"endpoints": {"first": {"__op__": "unset"}}}}
    assert apply_overrides(baseline, merge_config_updates(overlay, removed)).llm.endpoints == (
        second,
    )
    with pytest.raises(ValueError, match="base_url is required"):
        apply_overrides(baseline, {"llm": {"endpoints": {"unknown": {"notes": "bad"}}}})
    restored = {"llm": {"endpoints": {"first": {"__op__": "replace", "base_url": "http://new/v1"}}}}
    assert (
        apply_overrides(baseline, merge_config_updates(removed, restored))
        .llm.endpoints[0]
        .generation.max_tokens
        is None
    )
    sparse_readd = {"llm": {"endpoints": {"first": {"base_url": "http://readd/v1"}}}}
    assert (
        apply_overrides(baseline, merge_config_updates(removed, sparse_readd))
        .llm.endpoints[0]
        .generation.max_tokens
        is None
    )


def test_dotted_endpoint_cli_and_file_scope(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("TOAS_SYSTEM_CONFIG", str(tmp_path / "system.toml"))
    (tmp_path / "system.toml").write_text(
        '[llm.endpoints.first]\nbase_url = "http://first/v1"\n[llm.endpoints.second]\nbase_url = "http://second/v1"\n',
        encoding="utf-8",
    )
    session = tmp_path / "session.md"
    transcript = ""

    def submit(command):
        nonlocal transcript
        transcript += f"\n## TOAS:USER\n\n{command}\n"
        session.write_text(transcript, encoding="utf-8")
        output = StringIO()
        with redirect_stdout(output):
            run_step(session_path=str(session))
        rendered = output.getvalue()
        transcript += rendered
        return rendered

    assert "config updated" in submit(
        "/config set llm.endpoints.first.default_model inherited --scope workspace"
    )
    assert '"inherited"' in (tmp_path / ".toas/config.toml").read_text()
    assert "model=inherited" in submit("/config endpoint list")
    change = submit("/config set llm.endpoints.first.default_model temporary")
    assert "llm.endpoints.first.default_model: inherited -> temporary" in change
    assert "llm.endpoints:" not in change and "http://second/v1" not in change
    assert "/config unset llm.endpoints.first.generation.effort" in submit(
        "/config set llm.endpoints.first.generation.effort high"
    )
    assert "/config set llm.endpoints.first.models ''" in submit(
        "/config set llm.endpoints.first.models one,two"
    )
    assert "model=temporary" in submit("/config endpoint list")
    assert "Unset override" in submit("/config unset llm.endpoints.first.default_model")
    listing = submit("/config endpoint list")
    assert "model=inherited" in listing and "second: http://second/v1" in listing
    assert "effective changes" in submit(
        "/config set llm.endpoints " + '\'{"second": {"notes": "catalog edit"}}\''
    )
    assert "base_url is required" in submit("/config set llm.endpoints.unknown.notes bad")
    assert "removed endpoint first" in submit("/config endpoint remove first")
    listing = submit("/config endpoint list")
    assert "first:" not in listing and "second:" in listing
    assert "added endpoint dotted.name" in submit(
        "/config endpoint add dotted.name http://dotted/v1"
    )
    assert "updated endpoint dotted.name.notes" in submit(
        "/config endpoint set dotted.name.notes observed"
    )
    assert "llm.endpoints.dotted.name.generation.effort: None -> low" in submit(
        "/config set llm.endpoints.dotted.name.generation.effort low"
    )
    assert "effort = low" in submit(
        "/config show llm.endpoints.dotted.name.generation.effort --flat"
    )
    assert "Unset override" in submit("/config unset llm.endpoints.dotted.name.generation.effort")
    assert "effort = None" in submit(
        "/config show llm.endpoints.dotted.name.generation.effort --flat"
    )
    assert "Unset override" in submit("/config unset llm.endpoints.dotted.name.base_url")
    assert "dotted.name:" not in submit("/config endpoint list")


def test_keyed_profile_and_legacy_scoped_file_conversion(tmp_path, monkeypatch):
    from toas.config import config_value_choices
    from toas.runtime.policy_edges import build_config_sources
    from toas.runtime.scoped_config import write_scoped_config_value

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    path = tmp_path / "toas.toml"
    path.write_text(
        '[[llm.endpoints]]\nid = "first"\nbase_url = "http://first/v1"\nprofile = "llama-cpp"\n',
        encoding="utf-8",
    )
    write_scoped_config_value(
        "workspace",
        "llm.endpoints.first.default_model",
        action="set",
        value="first-model",
        workdir=tmp_path,
    )
    import tomllib

    file_nested = tomllib.loads(path.read_text())
    assert file_nested["llm"]["endpoints"]["first"]["default_model"] == "first-model"
    baseline = config_from_file(path)
    overlay = {"llm": {"endpoints": {"first": {"notes": "reviewed"}}}}
    config = apply_overrides(baseline, overlay)
    assert config.llm.wire.endpoint_profiles == {"first": "llama-cpp"}
    assert config.llm.endpoints[0].notes == "reviewed"
    assert 'profile = "llama-cpp"' in serialize_operator_config_toml(config)
    sources = build_config_sources(
        file_nested=file_nested, session_overrides=overlay, operator_config=config
    )
    assert sources["llm.endpoints.first.profile"] == "config_file"
    assert sources["llm.endpoints.first.notes"] == "session_override"
    assert config_value_choices("llm.endpoints.first.generation.cache_prompt") == ("true", "false")
    assert config_value_choices("llm.endpoints.first.generation.effort")
    assert config_value_choices("llm.endpoints.first.notes") is None
    write_scoped_config_value(
        "workspace", "llm.endpoints.first.default_model", action="unset", workdir=tmp_path
    )
    assert config_from_file(path).llm.endpoints[0].default_model == ""
    with pytest.raises(ValueError, match="unknown provider profile"):
        apply_overrides(config, {"llm": {"endpoints": {"first": {"profile": "unknown"}}}})
    with pytest.raises(ValueError, match="non-empty endpoint IDs"):
        apply_overrides(config, {"llm": {"endpoints": {"": {"base_url": "http://bad/v1"}}}})
    with pytest.raises(ValueError, match="expected __op__"):
        apply_overrides(config, {"llm": {"endpoints": {"first": {"__op__": "remove"}}}})

    assert (
        merge_config_updates(overlay, file_nested)["llm"]["endpoints"]
        == file_nested["llm"]["endpoints"]
    )


def test_unset_legacy_snapshot_field_in_durable_replay(tmp_path, monkeypatch):
    from toas.graph import active_config_overrides, read_log
    from toas.runtime.policy_edges import load_operator_config_for_workdir

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("TOAS_SYSTEM_CONFIG", str(tmp_path / "system.toml"))
    (tmp_path / "system.toml").write_text(
        '[llm.endpoints.first]\nbase_url = "http://first/v1"\ndefault_model = "file-model"\n[llm.endpoints.second]\nbase_url = "http://second/v1"\n[llm.endpoints.first.generation]\nmax_tokens = 42\neffort = "low"\n',
        encoding="utf-8",
    )
    journal = tmp_path / ".toas/events.jsonl"
    journal.parent.mkdir()
    session = tmp_path / ".toas/session.md"
    transcript = ""

    def submit(command):
        nonlocal transcript
        transcript += f"\n## TOAS:USER\n\n{command}\n"
        session.write_text(transcript, encoding="utf-8")
        output = StringIO()
        with redirect_stdout(output):
            run_step(session_path=str(session))
        rendered = output.getvalue()
        transcript += rendered
        return rendered

    assert "added endpoint first" in submit("/config endpoint add first http://snapshot/v1")
    # Build an old-version journal fixture with a source-linked replacement payload.
    import json

    events = read_log(str(journal))
    for event in events:
        if event.get("kind") == "config_override":
            event["payload"] = {
                "llm": {
                    "endpoints": [
                        {
                            "id": "first",
                            "base_url": "http://snapshot/v1",
                            "default_model": "old-model",
                            "generation": {"max_tokens": 99, "effort": "high"},
                        }
                    ]
                }
            }
    journal.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    assert "model=old-model" in submit("/config endpoint list")
    assert "temporary-model" in submit(
        "/config set llm.endpoints.first.default_model temporary-model"
    )
    assert "Unset override" in submit("/config unset llm.endpoints.first.default_model")
    assert "Unset override" in submit("/config unset llm.endpoints.first.generation.max_tokens")
    assert "Unset override" in submit("/config unset llm.endpoints.first.generation.effort")
    listing = submit("/config endpoint list")
    assert "model=file-model" in listing and "second:" not in listing
    config = load_operator_config_for_workdir(tmp_path)
    assert [entry.id for entry in config.llm.endpoints] == ["first"]
    assert config.llm.endpoints[0].base_url == "http://snapshot/v1"
    assert config.llm.endpoints[0].generation.max_tokens == 42
    assert config.llm.endpoints[0].generation.effort == "low"
    assert active_config_overrides(read_log(str(journal)))["llm"]["endpoints"]["first"][
        "__inherit__"
    ] == ["default_model", "generation.effort", "generation.max_tokens"]
