from toas.config import EndpointCatalogEntry, EndpointModelObservation
from toas.llm import Settings
from toas.runtime.model_observations import merge_endpoint_model_ids, observe_endpoint_models


def test_observe_endpoint_models_normalizes_openai_and_gemini_shapes():
    settings = Settings(llm_base_url="http://endpoint/v1", llm_model="requested")

    result = observe_endpoint_models(
        settings,
        fetcher=lambda _settings: {
            "data": [{"id": "served"}, {"id": " served "}, {"name": "ignored"}]
        },
    )

    assert result == {
        "endpoint": "http://endpoint/v1",
        "requested_model": "requested",
        "protocol": "openai-compatible",
        "status": "ok",
        "models": ("served", "ignored"),
    }


def test_observe_endpoint_models_reports_failures_without_mutation():
    settings = Settings(llm_base_url="http://endpoint/v1", llm_model="requested")

    result = observe_endpoint_models(
        settings, fetcher=lambda _settings: {"models": [{"name": "gemini"}]}
    )
    assert result["status"] == "ok"
    assert result["models"] == ("gemini",)

    unavailable = observe_endpoint_models(
        settings,
        fetcher=lambda _settings: (_ for _ in ()).throw(RuntimeError("offline")),
    )
    assert unavailable["status"] == "unavailable"
    assert unavailable["error"] == "offline"
    assert settings.llm_model == "requested"


def test_observe_endpoint_models_rejects_malformed_response():
    result = observe_endpoint_models(Settings(), fetcher=lambda _settings: {"unexpected": []})
    assert result["status"] == "malformed"
    assert result["error"] == "endpoint response has no model list"

    non_object = observe_endpoint_models(Settings(), fetcher=lambda _settings: [])
    assert non_object["status"] == "malformed"
    assert non_object["error"] == "endpoint returned a non-object response"

    skipped = observe_endpoint_models(
        Settings(),
        fetcher=lambda _settings: {"data": ["skip", {"id": 42}, {"id": "kept"}]},
    )
    assert skipped["models"] == ("kept",)


def test_observe_endpoint_models_preserves_raw_response_when_requested():
    result = observe_endpoint_models(
        Settings(llm_provider="openai"),
        fetcher=lambda _settings, **_kwargs: {
            "data": [{"id": "/models/Qwen/model.gguf"}],
            "_raw_response": '{"data":[{"id":"/models/Qwen/model.gguf"}]}',
        },
        include_raw=True,
    )

    assert result["raw_response"] == '{"data":[{"id":"/models/Qwen/model.gguf"}]}'
    assert result["models"] == ("/models/Qwen/model.gguf",)


def test_observe_endpoint_models_falls_back_for_legacy_fetcher():
    result = observe_endpoint_models(
        Settings(), fetcher=lambda _settings: {"data": [{"id": "served"}]}, include_raw=True
    )
    assert result["models"] == ("served",)


def test_observe_endpoint_models_reraises_unrelated_fetcher_type_error():
    def broken_fetcher(_settings, **_kwargs):
        raise TypeError("broken fetcher")

    result = observe_endpoint_models(Settings(), fetcher=broken_fetcher, include_raw=True)
    assert result["status"] == "unavailable"
    assert result["error"] == "broken fetcher"


def test_merge_endpoint_model_ids_preserves_metadata_and_existing_order():
    endpoint = EndpointCatalogEntry(
        id="local",
        base_url="http://endpoint/v1",
        default_model="default",
        models=("old",),
        tags=("local",),
        notes="curated",
    )

    merged = merge_endpoint_model_ids(endpoint, ("new", "old", "", " new "))

    assert merged.models == ("old", "new")
    assert merged.default_model == "default"
    assert merged.tags == ("local",)
    assert merged.notes == "curated"


def test_merge_endpoint_model_ids_records_observation_freshness():
    endpoint = EndpointCatalogEntry(
        id="local",
        base_url="http://endpoint/v1",
        models=("old", "stale"),
        model_observations=(
            EndpointModelObservation(id="old", last_seen="2026-09-07T10:00:00+00:00"),
        ),
    )

    merged = merge_endpoint_model_ids(
        endpoint, ("old", "new"), observed_at="2026-09-07T11:00:00+00:00"
    )

    assert merged.models == ("old", "stale", "new")
    assert [(item.id, item.last_seen) for item in merged.model_observations] == [
        ("old", "2026-09-07T11:00:00+00:00"),
        ("new", "2026-09-07T11:00:00+00:00"),
    ]
