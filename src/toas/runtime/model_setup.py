"""Discovery-to-selection affordances, retaining endpoint API identifiers."""

import shlex

from ..config import OperatorConfig

MODEL_SELECTION_PREFIX = "Model selection: "


def render_model_selection(target: str, *, endpoint: str = "", model: str = "") -> str:
    fields = [f"target={target}"]
    if endpoint:
        fields.extend([f"endpoint={endpoint}", f"model={model}"])
    return MODEL_SELECTION_PREFIX + shlex.join(fields)


def parse_model_selection(content: str) -> dict | None:
    """Read one complete, editable model-selection declaration."""
    if not content.startswith(MODEL_SELECTION_PREFIX) or "\n" in content:
        return None
    try:
        parts = shlex.split(content.removeprefix(MODEL_SELECTION_PREFIX))
        fields = dict(part.split("=", 1) for part in parts)
    except ValueError:
        return None
    if (
        len(fields) != len(parts)
        or set(fields) not in ({"target"}, {"target", "endpoint", "model"})
        or not all(fields.values())
    ):
        return None
    target = fields.pop("target")
    llm: dict = {"target": target}
    if fields:
        llm["targets"] = {target: fields}
    return {"llm": llm}


def selection_commands(endpoint) -> list[str]:
    models = tuple(dict.fromkeys(endpoint.models))
    labels = [model.rsplit("/", 1)[-1] for model in models]
    return [
        "/model select " + shlex.join([endpoint.id, label if labels.count(label) == 1 else model])
        for model, label in zip(models, labels, strict=True)
    ]


def discovered_model_selection(config: OperatorConfig, endpoint_id: str, model: str) -> dict:
    from .operator_command_config_help import _target_id_for_model

    endpoint = next((item for item in config.llm.endpoints if item.id == endpoint_id), None)
    if endpoint is None:
        raise ValueError(f"unknown endpoint: {endpoint_id}")
    if not model.strip():
        raise ValueError("model ID must be non-empty")
    matches = [item for item in dict.fromkeys(endpoint.models) if item.rsplit("/", 1)[-1] == model]
    if model in endpoint.models or not matches:
        matches = [model]
    if len(matches) > 1:
        raise ValueError(
            f"model is not uniquely identified in {endpoint_id}: {model}\nuse /models known {endpoint_id} for selection commands"
        )
    model_id = matches[0]
    existing = next(
        (
            item
            for item in config.llm.targets
            if item.endpoint == endpoint_id and item.model == model_id
        ),
        None,
    )
    target_id = existing.id if existing else _target_id_for_model(endpoint_id, model_id)
    base_id = target_id
    suffix = 2
    while existing is None and any(item.id == target_id for item in config.llm.targets):
        target_id = f"{base_id}-{suffix}"
        suffix += 1
    fields: dict
    if existing is None:
        fields = {
            "config_update": {
                "llm": {
                    "target": target_id,
                    "targets": {target_id: {"endpoint": endpoint_id, "model": model_id}},
                }
            }
        }
    else:
        fields = {
            "policy_update": {
                "key": "llm.target",
                "scope": "session",
                "action": "set",
                "value": target_id,
            }
        }
    fields["content"] = render_model_selection(target_id, endpoint=endpoint_id, model=model_id)
    return fields


def recover_legacy_model_selection(
    events: list[dict], args: list[str], acknowledgment: str, source_id: str | None = None
) -> dict | None:
    """Recover an omitted API model ID only from a matching immutable outcome."""
    results = {
        event.get("related_to")
        for event in events
        if event.get("kind") == "command_result"
        and event["payload"].get("ok") is True
        and event["payload"].get("content") == acknowledgment
    }
    sources = {
        event.get("related_to")
        for event in events
        if event.get("kind") == "command_request"
        and event["payload"].get("id") in results
        and event["payload"].get("command") == "model"
        and event["payload"].get("args") == ["select", *args]
    }
    if source_id in sources:
        sources = {source_id}
    routes = set()
    selected_targets = set()
    for event in events:
        if event.get("related_to") not in sources:
            continue
        if event.get("kind") == "policy_override" and event["payload"].get("key") == "llm.target":
            selected_targets.add(event["payload"]["value"])
        if event.get("kind") == "config_override":
            llm = event["payload"].get("llm", {})
            target = llm.get("target")
            entry = llm.get("targets", {}).get(target, {})
            if target and entry.get("endpoint") and entry.get("model"):
                routes.add((target, entry["endpoint"], entry["model"]))
    selected_targets.update(target for target, _, _ in routes)
    if len(routes) > 1 or len(selected_targets) > 1:
        raise ValueError(
            "legacy model selection is ambiguous; repeat /model select with the exact API model ID"
        )
    if routes:
        target, endpoint, model = routes.pop()
        return {
            "llm": {"target": target, "targets": {target: {"endpoint": endpoint, "model": model}}}
        }
    return {"llm": {"target": selected_targets.pop()}} if selected_targets else None
