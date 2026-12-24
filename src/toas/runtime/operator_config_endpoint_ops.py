from __future__ import annotations

import shlex

from ..config import EndpointCatalogEntry, OperatorConfig
from ..config_parsing import endpoint_config_address, normalize_endpoint_set_value
from .operator_command_context import OperatorCommandContext
from .result_nodes import make_result_node

_ENDPOINT_USAGE = (
    "usage: /config endpoint [list|add|set|remove|capture] ...\n"
    "  add NAME BASE_URL\n"
    "  set NAME.FIELD VALUE\n"
    "  set NAME FIELD VALUE\n"
    "  remove NAME\n"
    "  capture NAME\n"
    "fields: base_url, default_model, models, provider, api_key_source, api_key_ref, notes, generation.<trait>, rate_limit.<trait>\n"
    "next: /models refresh NAME, then /config target add --all-known NAME"
)
_ENDPOINT_SET_USAGE = (
    "usage: /config endpoint set NAME.FIELD VALUE | /config endpoint NAME set FIELD VALUE\n"
    "fields: base_url, default_model, models, provider, api_key_source, api_key_ref, notes, generation.<trait>, rate_limit.<trait>\n"
    "environment-variable auth: set NAME.api_key_ref ENV_VAR_NAME "
    "(api_key_source defaults to env; api_key_ref defaults to TOAS_LLM_API_KEY)"
)


def _result_node(content: str, *, step_mod, context: OperatorCommandContext, **fields) -> dict:
    return make_result_node(
        content, origin_role=context.frontier_role, origin_kind="slash_command", **fields
    )


def _endpoint_list_result(
    args: list[str], *, step_mod=None, context: OperatorCommandContext
) -> list[dict]:
    if len(args) != 2:
        raise ValueError("usage: /config endpoint list")
    if not context.config.llm.endpoints:
        return [_result_node("no configured endpoints", step_mod=step_mod, context=context)]
    lines = ["configured endpoints:"]
    for endpoint in context.config.llm.endpoints:
        lines.append(
            f"- {endpoint.id}: {endpoint.base_url} (model={endpoint.default_model or '-'})"
        )
    return [_result_node("\n".join(lines), step_mod=step_mod, context=context)]


def _endpoint_add_result(
    args: list[str], *, step_mod=None, context: OperatorCommandContext
) -> list[dict]:
    if len(args) != 4:
        raise ValueError("usage: /config endpoint add NAME BASE_URL")
    endpoint_id = args[2].strip()
    base_url = args[3].strip()
    if not endpoint_id or not base_url:
        raise ValueError("endpoint NAME/BASE_URL must be non-empty")
    endpoints_updated = {
        endpoint_id: {
            "__op__": "replace",
            "base_url": base_url,
            "default_model": "",
            "models": [],
            "api_key_source": "env",
            "api_key_ref": "TOAS_LLM_API_KEY",
            "provider": "",
            "tags": [],
            "notes": "",
            "models_last_refreshed_at": "",
        }
    }
    return [
        _result_node(
            f"added endpoint {endpoint_id}\n"
            f"next: /models refresh {endpoint_id}\n"
            "then: use a selection command from the discovered model list\n"
            f"if authentication is required: /config endpoint set {endpoint_id}.api_key_ref ENV_VAR_NAME (defaults to TOAS_LLM_API_KEY)",
            step_mod=step_mod,
            context=context,
            config_update={"llm": {"endpoints": endpoints_updated}},
        )
    ]


def _endpoint_remove_result(
    args: list[str], *, step_mod=None, context: OperatorCommandContext
) -> list[dict]:
    if len(args) != 3:
        raise ValueError("usage: /config endpoint remove NAME")
    endpoint_id = args[2].strip()
    endpoints_updated = {endpoint_id: {"__op__": "unset"}}
    return [
        _result_node(
            f"removed endpoint {endpoint_id}",
            step_mod=step_mod,
            context=context,
            config_update={"llm": {"endpoints": endpoints_updated}},
        )
    ]


def _endpoint_set_result(
    args: list[str], *, step_mod=None, context: OperatorCommandContext
) -> list[dict]:
    if len(args) == 5 and args[2] == "set":
        endpoint_id = args[1].strip()
        field = args[3].strip()
        raw_value = args[4]
    elif len(args) == 5 and args[1] == "set":
        endpoint_id = args[2].strip()
        field = args[3].strip()
        raw_value = args[4]
    elif len(args) == 4 and args[1] == "set":
        endpoint_target = args[2]
        if "." not in endpoint_target:
            raise ValueError(_ENDPOINT_SET_USAGE)
        endpoint_id, field = endpoint_config_address(f"llm.endpoints.{endpoint_target}") or tuple(
            endpoint_target.split(".", 1)
        )
        endpoint_id = endpoint_id.strip()
        field = field.strip()
        raw_value = args[3]
    else:
        raise ValueError(_ENDPOINT_SET_USAGE)

    if not any(item.id == endpoint_id for item in context.config.llm.endpoints):
        raise ValueError(f"unknown endpoint id: {endpoint_id}")
    canonical_field, value = normalize_endpoint_set_value(field, raw_value)
    item = {canonical_field: value}
    if "." in canonical_field:
        prefix, sub = canonical_field.split(".", 1)
        item = {prefix: {sub: value}}
    return [
        _result_node(
            f"updated endpoint {endpoint_id}.{canonical_field}",
            step_mod=step_mod,
            context=context,
            config_update={"llm": {"endpoints": {endpoint_id: item}}},
        )
    ]


def _endpoint_capture_result(
    args: list[str], *, step_mod, context: OperatorCommandContext
) -> list[dict]:
    if len(args) != 3:
        raise ValueError("usage: /config endpoint capture NAME")
    endpoint_id = args[2].strip()
    settings = step_mod.Settings.from_env()
    endpoints_updated = {
        endpoint_id: {
            "__op__": "replace",
            "base_url": settings.llm_base_url,
            "default_model": settings.llm_model,
            "models": [settings.llm_model] if settings.llm_model else [],
            "api_key_source": "env",
            "api_key_ref": "TOAS_LLM_API_KEY",
            "provider": getattr(settings, "llm_provider", ""),
            "tags": [],
            "notes": "captured from current TOAS_LLM_* runtime",
            "models_last_refreshed_at": "",
        }
    }
    return [
        _result_node(
            f"captured endpoint {endpoint_id} from current runtime",
            step_mod=step_mod,
            context=context,
            config_update={"llm": {"endpoints": endpoints_updated}},
        )
    ]


def config_endpoint_result(
    args: list[str], *, step_mod, context: OperatorCommandContext
) -> list[dict]:
    if len(args) < 2:
        raise ValueError(_ENDPOINT_USAGE)
    if len(args) >= 3 and args[2] == "set":
        return _endpoint_set_result(args, step_mod=step_mod, context=context)
    handlers = {
        "list": _endpoint_list_result,
        "add": _endpoint_add_result,
        "remove": _endpoint_remove_result,
        "set": _endpoint_set_result,
        "capture": _endpoint_capture_result,
    }
    handler = handlers.get(args[1])
    if handler is None:
        raise ValueError(_ENDPOINT_USAGE)
    return handler(args, step_mod=step_mod, context=context)


def endpoint_declaration_update(args: list[str], *, config: OperatorConfig) -> dict:
    """Reconstitute deterministic endpoint declarations without external probes."""
    context = OperatorCommandContext(
        execute=None,
        events=[],
        working=[],
        frontier_role="user",
        transcript="",
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[],
        config=config,
        config_sources=None,
        already_executed_indices=None,
    )
    if len(args) >= 3 and args[2] == "set":
        return _endpoint_set_result(args, context=context)[0]["config_update"]
    handlers = {
        "add": _endpoint_add_result,
        "set": _endpoint_set_result,
        "remove": _endpoint_remove_result,
    }
    return handlers[args[1]](args, context=context)[0]["config_update"]


_ENDPOINT_SCALAR_FIELDS = (
    "base_url",
    "default_model",
    "api_key_source",
    "api_key_ref",
    "provider",
    "notes",
)
_ENDPOINT_GENERATION_FIELDS = (
    "thinking_mode",
    "thinking_budget_tokens",
    "max_tokens",
    "max_retries",
    "retry_delay_s",
    "transport_mode",
    "effort",
    "avoid_terms",
    "id_slot",
    "cache_prompt",
)
_ENDPOINT_RATE_LIMIT_FIELDS = ("min_interval_s", "requests_per_minute")


def format_config_set_value(dotted_key: str, value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        if dotted_key in {"runtime.python_runtime", "runtime.powershell_runtime"}:
            return " ".join(str(item) for item in value)
        if dotted_key == "runtime.shell_runtime":
            return shlex.join(str(item) for item in value)
        return ",".join(str(item) for item in value)
    return str(value)


def _format_endpoint_field_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "none"
    if isinstance(value, (list, tuple)):
        return ",".join(str(item) for item in value)
    return str(value)


def endpoint_override_commands(
    base_endpoints: tuple[EndpointCatalogEntry, ...],
    effective_endpoints: tuple[EndpointCatalogEntry, ...],
    endpoint_edits: object = None,
) -> list[str]:
    """Serialize deliberate endpoint deltas against file config into /config endpoint commands."""
    base_by_id = {entry.id: entry for entry in base_endpoints}
    effective_by_id = {entry.id: entry for entry in effective_endpoints}
    commands = [
        shlex.join(["/config", "endpoint", "remove", entry.id])
        for entry in base_endpoints
        if entry.id not in effective_by_id
    ]
    for entry in effective_endpoints:
        baseline = base_by_id.get(entry.id)
        if (
            isinstance(endpoint_edits, dict)
            and endpoint_edits.get(entry.id, {}).get("__op__") == "replace"
        ):
            baseline = None
        if baseline is None:
            commands.append(shlex.join(["/config", "endpoint", "add", entry.id, entry.base_url]))
            baseline = EndpointCatalogEntry(id=entry.id, base_url=entry.base_url)
        field_groups = (
            ("", _ENDPOINT_SCALAR_FIELDS, baseline, entry),
            ("generation.", _ENDPOINT_GENERATION_FIELDS, baseline.generation, entry.generation),
            ("rate_limit.", _ENDPOINT_RATE_LIMIT_FIELDS, baseline.rate_limit, entry.rate_limit),
        )
        for prefix, fields, base_obj, curr_obj in field_groups:
            for field in fields:
                curr_val = getattr(curr_obj, field)
                if curr_val != getattr(base_obj, field):
                    commands.append(
                        shlex.join(
                            [
                                "/config",
                                "endpoint",
                                "set",
                                f"{entry.id}.{prefix}{field}",
                                _format_endpoint_field_value(curr_val),
                            ]
                        )
                    )
    return commands


def model_select_command(
    base_config: OperatorConfig, effective_config: OperatorConfig, target: str
) -> str:
    """Return canonical /model select command for a continuation policy overlay."""
    if all(item.id != target for item in base_config.llm.targets):
        effective_target = next(
            (item for item in effective_config.llm.targets if item.id == target), None
        )
        if effective_target is not None and effective_target.endpoint and effective_target.model:
            return shlex.join(
                ["/model", "select", effective_target.endpoint, effective_target.model]
            )
    return shlex.join(["/model", "select", target])
