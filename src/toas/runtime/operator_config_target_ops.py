from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

from .. import config_parsing
from .operator_command_context import OperatorCommandContext
from .operator_config_overviews import config_target_overview, render_target_list

_TARGET_USAGE = (
    "usage: /config target [list|add|set|remove|show] ...\n"
    "  set NAME FIELD VALUE\n"
    "  NAME set FIELD VALUE"
)
_ENDPOINT_BOOTSTRAP_USAGE = (
    "usage: /config endpoint bootstrap NAME BASE_URL "
    "[--refresh] [--targets | --target MODEL [--select]]"
)
_TARGET_FIELDS = {
    "endpoint",
    "model",
    "generation.thinking_mode",
    "generation.thinking_budget_tokens",
    "generation.max_tokens",
    "generation.max_retries",
    "generation.retry_delay_s",
    "generation.transport_mode",
    "generation.effort",
    "generation.avoid_terms",
    "generation.id_slot",
    "generation.cache_prompt",
    "tags",
    "notes",
}


@dataclass(frozen=True)
class _BootstrapRequest:
    endpoint_id: str
    base_url: str
    refresh: bool
    all_targets: bool
    target_model: str | None
    select: bool


def _target_config_update(target_id: str, values: dict) -> dict:
    return {"llm": {"targets": {target_id: values}}}


def target_id_for_model(endpoint_id: str, model_id: str) -> str:
    parts = []
    for value in (endpoint_id, model_id.rsplit("/", 1)[-1]):
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip()).strip("-._")
        if slug:
            parts.append(slug)
    return "-".join(parts)


def _known_endpoint(context: OperatorCommandContext, endpoint_id: str):
    return next(
        (endpoint for endpoint in context.config.llm.endpoints if endpoint.id == endpoint_id), None
    )


def _endpoint_config_dict(endpoint) -> dict:
    return {
        "id": endpoint.id,
        "base_url": endpoint.base_url,
        "default_model": endpoint.default_model,
        "models": list(endpoint.models),
        "api_key_source": endpoint.api_key_source,
        "api_key_ref": endpoint.api_key_ref,
        "provider": endpoint.provider,
        "tags": list(endpoint.tags),
        "notes": endpoint.notes,
        "models_last_refreshed_at": endpoint.models_last_refreshed_at,
        "model_observations": [
            {"id": item.id, "last_seen": item.last_seen} for item in endpoint.model_observations
        ],
    }


def _promote_endpoint_targets(
    endpoint_id: str,
    models: Sequence[str],
    existing_targets: Sequence[Any],
) -> tuple[dict[str, dict[str, str]], list[str]]:
    existing = {target.id for target in existing_targets}
    additions: dict[str, dict[str, str]] = {}
    skipped: list[str] = []
    for model_id in models:
        target_id = target_id_for_model(endpoint_id, model_id)
        if not target_id or target_id in existing or target_id in additions:
            skipped.append(target_id or model_id)
            continue
        additions[target_id] = {"endpoint": endpoint_id, "model": model_id}
    return additions, skipped


def _parse_bootstrap_args(args: list[str]) -> _BootstrapRequest:
    if len(args) < 4 or args[1] != "bootstrap":
        raise ValueError(_ENDPOINT_BOOTSTRAP_USAGE)
    endpoint_id = args[2].strip()
    base_url = args[3].strip()
    if not endpoint_id or not base_url:
        raise ValueError(_ENDPOINT_BOOTSTRAP_USAGE)
    flags: set[str] = set()
    target_model: str | None = None
    i = 4
    while i < len(args):
        token = args[i]
        if token == "--target":
            if (
                target_model is not None
                or "--targets" in flags
                or i + 1 >= len(args)
                or not args[i + 1].strip()
            ):
                raise ValueError(_ENDPOINT_BOOTSTRAP_USAGE)
            target_model = args[i + 1].strip()
            i += 2
        elif token in {"--refresh", "--select", "--targets"}:
            if token in flags or (token == "--targets" and target_model is not None):
                raise ValueError(_ENDPOINT_BOOTSTRAP_USAGE)
            flags.add(token)
            i += 1
        else:
            raise ValueError(_ENDPOINT_BOOTSTRAP_USAGE)
    if "--select" in flags and target_model is None:
        raise ValueError("/config endpoint bootstrap --select requires --target MODEL")
    if "--targets" in flags and "--refresh" not in flags:
        raise ValueError("/config endpoint bootstrap target promotion requires --refresh")
    return _BootstrapRequest(
        endpoint_id=endpoint_id,
        base_url=base_url,
        refresh="--refresh" in flags,
        all_targets="--targets" in flags,
        target_model=target_model,
        select="--select" in flags,
    )


def _refresh_bootstrap_endpoint(
    endpoint: Any, *, step_mod: Any, config: Any
) -> tuple[Any, str | None]:
    from ..llm_harness import fetch_models
    from ..secrets import resolve_secret
    from .model_observations import merge_endpoint_model_ids, observe_endpoint_models
    from .policy_edges import settings_for_runtime

    base_settings = settings_for_runtime(config)[0]
    settings = step_mod.Settings(
        llm_base_url=endpoint.base_url,
        llm_api_key=resolve_secret(
            source=endpoint.api_key_source,
            ref=endpoint.api_key_ref,
            default=base_settings.llm_api_key,
        ),
        llm_model=base_settings.llm_model,
        llm_trace=base_settings.llm_trace,
        llm_transport_mode=base_settings.llm_transport_mode,
        llm_stream_mode=base_settings.llm_stream_mode,
        llm_provider=base_settings.llm_provider,
        llm_ca_file=base_settings.llm_ca_file,
    )
    observation = observe_endpoint_models(settings, fetcher=fetch_models)
    if observation["status"] != "ok":
        return endpoint, (
            f"endpoint bootstrap failed during model refresh: {observation['status']}\n"
            f"error: {observation['error']}\n"
            "no endpoint or target changes were written"
        )
    refreshed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    updated = replace(
        merge_endpoint_model_ids(endpoint, observation.get("models", ()), observed_at=refreshed_at),
        models_last_refreshed_at=refreshed_at,
    )
    return updated, None


def _bootstrap_target_additions(
    req: _BootstrapRequest, endpoint: Any, existing_targets: Sequence[Any]
) -> tuple[dict[str, dict[str, str]], list[str], str | None]:
    if req.all_targets:
        additions, _skipped = _promote_endpoint_targets(
            req.endpoint_id, endpoint.models, existing_targets
        )
        return additions, [f"target promotion: {len(additions)} created"], None
    if req.target_model is not None:
        if req.refresh and req.target_model not in endpoint.models:
            return (
                {},
                [],
                (
                    f"endpoint bootstrap could not find requested model: {req.target_model}\n"
                    f"known models: {', '.join(endpoint.models) or '(none)'}\n"
                    "no endpoint or target changes were written"
                ),
            )
        target_id = target_id_for_model(req.endpoint_id, req.target_model)
        if any(target.id == target_id for target in existing_targets):
            raise ValueError(f"model target already exists: {target_id}")
        return (
            {target_id: {"endpoint": req.endpoint_id, "model": req.target_model}},
            [f"target promotion: created {target_id}"],
            None,
        )
    return {}, [], None


def config_endpoint_bootstrap_result(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> str | tuple[str, dict]:
    req = _parse_bootstrap_args(args)
    if _known_endpoint(context, req.endpoint_id) is not None:
        raise ValueError(
            f"endpoint already exists: {req.endpoint_id}\n"
            f"hint: use /config endpoint set {req.endpoint_id}.<field> VALUE"
        )
    from ..config import EndpointCatalogEntry

    endpoint = EndpointCatalogEntry(id=req.endpoint_id, base_url=req.base_url)
    phase_lines = [f"endpoint definition: {req.endpoint_id} = {req.base_url}"]
    if req.refresh:
        endpoint, refresh_error = _refresh_bootstrap_endpoint(
            endpoint, step_mod=step_mod, config=context.config
        )
        if refresh_error is not None:
            return refresh_error
        phase_lines.append(f"model refresh: {len(endpoint.models)} known")

    additions, promotion_lines, promotion_error = _bootstrap_target_additions(
        req, endpoint, context.config.llm.targets
    )
    if promotion_error is not None:
        return promotion_error
    phase_lines.extend(promotion_lines)

    llm_update: dict[str, object] = {"endpoints": {endpoint.id: _endpoint_config_dict(endpoint)}}
    if additions:
        llm_update["targets"] = additions
    if req.select and req.target_model is not None:
        target_id = target_id_for_model(req.endpoint_id, req.target_model)
        llm_update["target"] = target_id
        phase_lines.append(f"active selection: {target_id}")
    else:
        phase_lines.append("active selection: unchanged")
    return "endpoint bootstrap complete\n" + "\n".join(phase_lines), {
        "config_update": {"llm": llm_update}
    }


def _config_target_bulk_add_result(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> str | tuple[str, dict]:
    if (
        len(args) not in {4, 5}
        or args[2] != "--all-known"
        or (len(args) == 5 and args[4] != "--preview")
    ):
        raise ValueError("usage: /config target add --all-known ENDPOINT [--preview]")
    endpoint_id = args[3].strip()
    endpoint = _known_endpoint(context, endpoint_id)
    if endpoint is None:
        raise ValueError(
            f"unknown endpoint: {endpoint_id}\nhint: use /config endpoint add NAME BASE_URL"
        )
    known_models = tuple(dict.fromkeys(model.strip() for model in endpoint.models if model.strip()))
    if not known_models:
        return (
            f"no known models for endpoint {endpoint_id}\n"
            f"hint: use /models refresh {endpoint_id} first"
        )
    additions, skipped = _promote_endpoint_targets(
        endpoint_id, known_models, context.config.llm.targets
    )
    preview = len(args) == 5
    lines = [f"{'planned' if preview else 'created'} model targets for endpoint {endpoint_id}:"]
    lines.extend(
        f"- {target_id}: model={values['model']}" for target_id, values in additions.items()
    )
    if skipped:
        lines.extend(
            ["", "skipped existing targets:", *(f"- {target_id}" for target_id in skipped)]
        )
    if not additions:
        lines.append("(no new targets)")
    fields = {} if preview or not additions else {"config_update": {"llm": {"targets": additions}}}
    return "\n".join(lines), fields


def _parse_nonneg_int(raw: str, *, dotted_key: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{dotted_key}: expected int") from exc
    if value < 0:
        raise ValueError(f"{dotted_key}: expected >= 0")
    return value


def _parse_nonneg_float(raw: str, *, dotted_key: str) -> float:
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{dotted_key}: expected float") from exc
    if value < 0:
        raise ValueError(f"{dotted_key}: expected >= 0")
    return value


def _parse_csv_list(raw: str, *, dotted_key: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


_TARGET_FIELD_PARSERS: dict[str, Callable[..., object]] = {
    "generation.thinking_budget_tokens": _parse_nonneg_int,
    "generation.max_tokens": _parse_nonneg_int,
    "generation.max_retries": _parse_nonneg_int,
    "generation.retry_delay_s": _parse_nonneg_float,
    "tags": _parse_csv_list,
    "generation.avoid_terms": _parse_csv_list,
    "generation.id_slot": config_parsing.parse_optional_int_nonnegative,
    "generation.cache_prompt": config_parsing.parse_optional_bool,
    "generation.thinking_mode": config_parsing.parse_choice_value,
    "generation.transport_mode": config_parsing.parse_choice_value,
    "generation.effort": config_parsing.parse_choice_value,
}


def _parse_target_field(field: str, raw_value: str) -> tuple[str, object]:
    if field not in _TARGET_FIELDS:
        raise ValueError(f"target field must be one of {', '.join(sorted(_TARGET_FIELDS))}")
    parser = _TARGET_FIELD_PARSERS.get(field)
    return field, parser(raw_value, dotted_key=field) if parser is not None else raw_value


def _apply_target_set(
    target_id: str,
    field_arg: str,
    val_arg: str,
    *,
    context: OperatorCommandContext,
) -> tuple[str, dict]:
    if not any(target.id == target_id for target in context.config.llm.targets):
        raise ValueError(f"unknown model target: {target_id}")
    field, value = _parse_target_field(field_arg, val_arg)
    target_values = (
        {field: value}
        if "." not in field
        else {field.split(".", 1)[0]: {field.split(".", 1)[1]: value}}
    )
    return f"updated model target {target_id}.{field}", {
        "config_update": _target_config_update(target_id, target_values)
    }


def _target_show_action(args: list[str], *, step_mod: Any, context: OperatorCommandContext) -> str:
    if len(args) != 3 or not args[2].strip():
        raise ValueError("usage: /config target show NAME")
    return config_target_overview(args[2].strip(), step_mod=step_mod, context=context)


def _target_list_action(args: list[str], *, step_mod: Any, context: OperatorCommandContext) -> str:
    if len(args) != 2:
        raise ValueError(_TARGET_USAGE)
    return render_target_list(context, step_mod=step_mod)


def _target_add_action(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> str | tuple[str, dict]:
    if args[2:3] == ["--all-known"]:
        return _config_target_bulk_add_result(args, step_mod=step_mod, context=context)
    if len(args) == 4:
        endpoint_id, model_id = args[2].strip(), args[3].strip()
        if not endpoint_id or not model_id:
            raise ValueError("usage: /config target add ENDPOINT MODEL")
        if _known_endpoint(context, endpoint_id) is None:
            raise ValueError(
                f"unknown endpoint: {endpoint_id}\nhint: use /config endpoint add NAME BASE_URL"
            )
        target_id = target_id_for_model(endpoint_id, model_id)
        if not target_id:
            raise ValueError("usage: /config target add ENDPOINT MODEL")
        if any(target.id == target_id for target in context.config.llm.targets):
            raise ValueError(f"model target already exists: {target_id}")
    elif len(args) == 5 and args[2].strip() and args[3].strip() and args[4].strip():
        target_id, endpoint_id, model_id = args[2].strip(), args[3].strip(), args[4].strip()
        if any(target.id == target_id for target in context.config.llm.targets):
            raise ValueError(f"model target already exists: {target_id}")
        if _known_endpoint(context, endpoint_id) is None:
            raise ValueError(f"unknown endpoint: {endpoint_id}\nhint: use /config endpoint list")
    else:
        raise ValueError("usage: /config target add NAME ENDPOINT MODEL")
    return f"added model target {target_id}", {
        "config_update": _target_config_update(
            target_id, {"endpoint": endpoint_id, "model": model_id}
        )
    }


def _target_set_action(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> tuple[str, dict]:
    if len(args) != 5 or not args[2].strip():
        raise ValueError("usage: /config target set NAME FIELD VALUE")
    return _apply_target_set(args[2].strip(), args[3], args[4], context=context)


def _target_remove_action(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> tuple[str, dict]:
    if len(args) != 3 or not args[2].strip():
        raise ValueError("usage: /config target remove NAME")
    target_id = args[2].strip()
    if not any(target.id == target_id for target in context.config.llm.targets):
        raise ValueError(f"unknown model target: {target_id}")
    return f"removed model target {target_id}", {
        "config_update": _target_config_update(target_id, {"__op__": "unset"})
    }


_TARGET_ACTIONS: dict[str, Callable[..., str | tuple[str, dict]]] = {
    "show": _target_show_action,
    "list": _target_list_action,
    "add": _target_add_action,
    "set": _target_set_action,
    "remove": _target_remove_action,
}


def config_target_result(
    args: list[str], *, step_mod: Any = None, context: OperatorCommandContext
) -> str | tuple[str, dict]:
    if len(args) < 2:
        raise ValueError(_TARGET_USAGE)
    if len(args) >= 3 and args[2] == "set":
        if len(args) != 5 or not args[1].strip():
            raise ValueError("usage: /config target <NAME> set FIELD VALUE")
        return _apply_target_set(args[1].strip(), args[3], args[4], context=context)
    if (len(args) >= 3 and args[2] == "show") or (
        len(args) == 2
        and any(target.id == args[1].strip() for target in context.config.llm.targets)
    ):
        return config_target_overview(args[1].strip(), step_mod=step_mod, context=context)
    handler = _TARGET_ACTIONS.get(args[1])
    if handler is None:
        raise ValueError(_TARGET_USAGE)
    return handler(args, step_mod=step_mod, context=context)
