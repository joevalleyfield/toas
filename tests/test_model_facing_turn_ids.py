from __future__ import annotations

from pathlib import Path

from toas.backend_policy import default_backend_policy
from toas.config import OperatorConfig, SessionPolicy, config_value_choices
from toas.graph import project_llm_input_from_messages, write_message_events
from toas.llm import Settings
from toas.operator_api import llm_input_messages
from toas.runtime.model_invocation_contracts import resolve_model_invocation


def test_model_turn_ids_config_choices_and_projection_contract() -> None:
    assert config_value_choices("session.model_turn_ids") == ("off", "short")

    m1 = {
        "id": "m_abc1234567890abcdef",
        "role": "user",
        "content": "First user turn",
        "turn_id": "alpha",
        "metadata": {"marker": "## TOAS:USER [alpha 20:00:00 5 tok m_a*bc1234]"},
    }
    m2 = {
        "id": "m_abx9876543210fedcba",
        "role": "user",
        "content": "Second adjacent user turn",
        "metadata": {},
    }
    m3 = {
        "id": "m_zzz1111222233334444",
        "role": "assistant",
        "content": "<think>internal</think>\nAssistant reply",
        "turn_id": "bravo",
        "metadata": {},
    }
    legacy = {"id": "n4", "role": "user", "content": "Legacy turn", "metadata": {}}

    # Default off leaves content untouched
    assert project_llm_input_from_messages([m1, m2, m3, legacy]) == [
        {"role": "user", "content": "First user turn\n\nSecond adjacent user turn"},
        {"role": "assistant", "content": "Assistant reply"},
        {"role": "user", "content": "Legacy turn"},
    ]

    # Short mode prepends compact prefix per message and keeps legacy unadorned
    projected = project_llm_input_from_messages([m1, m2, m3, legacy], model_turn_ids="short")
    assert projected == [
        {
            "role": "user",
            "content": "[alpha m_a*bc1234]\nFirst user turn\n\n[m_abx*9876]\nSecond adjacent user turn",
        },
        {
            "role": "assistant",
            "content": "[bravo m_z*zz1111]\nAssistant reply",
        },
        {
            "role": "user",
            "content": "Legacy turn",
        },
    ]

    # KV-cache stability: appending a later turn sharing m1's prefix never alters m1's rendered prefix
    m4 = {
        "id": "m_abc9999999999999999",
        "role": "user",
        "content": "Later colliding turn",
        "turn_id": "charlie",
        "metadata": {},
    }
    projected_after = project_llm_input_from_messages([m1, m2, m3, m4], model_turn_ids="short")
    assert projected_after[0] == projected[0]
    assert projected_after[1] == projected[1]
    assert projected_after[2] == {
        "role": "user",
        "content": "[charlie m_abc9*999]\nLater colliding turn",
    }


def test_model_turn_ids_wired_into_envelope_and_model_invocation(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    (tmp_path / ".toas").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".toas" / "config.toml").write_text(
        '[session]\nmodel_turn_ids = "short"\n', encoding="utf-8"
    )

    written = write_message_events(
        str(events_path),
        [
            {"role": "user", "content": "Hello", "turn_id": "alpha"},
            {"role": "assistant", "content": "Hi there", "turn_id": "bravo"},
        ],
    )
    envelope = llm_input_messages(events_path=events_path, envelope=True)
    assert envelope.messages[0]["content"].startswith("[alpha m_")
    assert envelope.messages[0]["content"].endswith("]\nHello")
    assert envelope.messages[1]["content"].startswith("[bravo m_")
    assert envelope.messages[1]["content"].endswith("]\nHi there")

    plan = resolve_model_invocation(
        working=written,
        operator_config=OperatorConfig(session=SessionPolicy(model_turn_ids="short")),
        base_settings=Settings(
            llm_base_url="http://127.0.0.1:8080/v1", llm_api_key="k", llm_model="m"
        ),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=default_backend_policy(),
        events_path=events_path,
        project_messages=project_llm_input_from_messages,
    )
    assert plan.messages == envelope.messages
