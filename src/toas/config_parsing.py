import json
import math
import shlex
from collections.abc import Callable
from dataclasses import asdict, fields

from .generation_effort import EFFORT_VALUES
from .shell_grants import normalize_shell_grants

ADVERTISEMENT_LANES = ("text-callable", "native", "none")
REASONING_ROUNDTRIP_MODES = ("off", "same_route", "cross_route")
SETTLED_CLAIMS_MODES = ("off", "operator", "all")

_CHOICE_MAP: dict[str, tuple[str, ...]] = {
    "generation.thinking_mode": ("disabled", "enabled"),
    "generation.transport_mode": ("chat_messages", "single_user_blob"),
    "generation.effort": EFFORT_VALUES,
    "extraction.shell_staging": ("auto", "manual"),
    "extraction.projection_shape": ("auto", "yaml", "shell"),
    "extraction.native_call_view": ("json", "python", "mixed"),
    "llm.api_key_source": ("env", "keyring"),
    "llm.reasoning_roundtrip": REASONING_ROUNDTRIP_MODES,
    "runtime.context_budget_mode": ("balanced", "strict"),
    "runtime.streaming_mode": ("enabled", "disabled"),
    "runtime.command_error_recovery": ("offline", "enabled", "disabled"),
    "runtime.async_runs": ("enabled", "disabled"),
    "runtime.async_backend_mode": ("local", "rpc"),
    "runtime.cancellation_mode": ("enabled", "disabled"),
    "runtime.thinking_stream_mode": ("enabled", "disabled"),
    "runtime.prompt_progress_mode": ("enabled", "disabled"),
    "health_timing.profile": ("default", "interactive", "patient"),
    "capability_advertisement.lane": ADVERTISEMENT_LANES,
    "capability_advertisement.profile": ("core", "full", "debug"),
    "prompt.mode": ("direct", "mimic"),
    "prompt.ingress": ("text-callable", "native", "none"),
    "prompt.output_profile": ("intention-tail", "plain"),
    "prompt.settled_claims": SETTLED_CLAIMS_MODES,
    "tool_writes.newline_style": ("auto", "lf", "crlf"),
    "session.continuation_name_format": ("datetime-slug", "datetime", "date-slug", "slug"),
    "session.telemetry_decorations": ("off", "compact", "inline", "comment"),
    "session.model_turn_ids": ("off", "short"),
    "session.turn_namespace_mode": ("shared_dense", "role_partitioned", "shared", "role"),
    "session.turn_user_namespace": ("numeric", "nato"),
    "session.turn_assistant_namespace": ("nato", "numeric"),
    "backend.mode": ("external", "managed-local"),
    "spill.default_mode": ("head_tail", "head", "tail", "error_focus", "head_shuf_tail"),
    "storage.reasoning_retention": ("none", "presence", "full"),
    "shell.user_sections": ("auto", "off", "xtrace"),
    "shell.assistant_sections": ("auto", "off", "xtrace"),
}


class ConfigValidationError(ValueError):
    """Invalid config values that callers can report without a traceback."""


def validate_llm_values(values: dict, policy_type) -> dict:
    roundtrip = values.get("reasoning_roundtrip", "off")
    if roundtrip not in REASONING_ROUNDTRIP_MODES:
        raise ValueError(
            f"llm.reasoning_roundtrip: expected {'|'.join(REASONING_ROUNDTRIP_MODES)}, got {roundtrip!r}"
        )
    normalized = {
        key: value
        for key, value in values.items()
        if key not in {"models", "effort_mappings", "continuation"}
    }
    unknown = sorted(normalized.keys() - {field.name for field in fields(policy_type)})
    if unknown:
        keys = ", ".join(f"llm.{key}" for key in unknown)
        hint = (
            "; API credentials use llm.api_key_source and llm.api_key_ref (default TOAS_LLM_API_KEY)"
            if "api_key" in unknown
            else ""
        )
        raise ConfigValidationError(f"invalid configuration: unknown config key: {keys}{hint}")
    return normalized


def build_valid_config_keys(operator_config_cls) -> frozenset[str]:
    return frozenset(
        f"{section}.{key}"
        for section, sub in asdict(operator_config_cls()).items()
        if isinstance(sub, dict)
        for key in sub
    )


def config_value_choices(
    dotted_key: str,
    *,
    valid_keys: frozenset[str],
    operator_config_cls,
) -> tuple[str, ...] | None:
    if (field := endpoint_config_field(dotted_key)) is not None:
        return ("true", "false") if field == "generation.cache_prompt" else _CHOICE_MAP.get(field)
    if dotted_key not in valid_keys:
        raise ValueError(f"unknown config key: {dotted_key}")
    if dotted_key in _CHOICE_MAP:
        return _CHOICE_MAP[dotted_key]
    canon = "shell.allowed_commands" if dotted_key == "shell.allowed" else dotted_key
    section_name, field_name = canon.split(".", 1)
    section_map = {f.name: f for f in fields(operator_config_cls)}
    sub_cls = section_map[section_name].default_factory()  # type: ignore[misc]
    current = getattr(sub_cls, field_name)
    if isinstance(current, bool) or dotted_key == "generation.cache_prompt":
        return ("true", "false")
    return None


def _field_default_for_key(dotted_key: str, *, operator_config_cls):
    canon = "shell.allowed_commands" if dotted_key == "shell.allowed" else dotted_key
    obj: object = operator_config_cls()
    for part in canon.split("."):
        if not hasattr(obj, part):
            raise ValueError(f"unknown config key: {dotted_key}")
        obj = getattr(obj, part)
    return obj


def _parse_int_nonnegative(raw: str, *, dotted_key: str) -> int:
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise ValueError(f"{dotted_key}: expected int, got {raw!r}") from exc
    if parsed < 0:
        raise ValueError(f"{dotted_key}: expected >= 0, got {raw!r}")
    return parsed


def _parse_int_positive(raw: str, *, dotted_key: str) -> int:
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise ValueError(f"{dotted_key}: expected positive int, got {raw!r}") from exc
    if parsed <= 0:
        raise ValueError(f"{dotted_key}: expected positive int, got {raw!r}")
    return parsed


def _parse_float_nonnegative(raw: str, *, dotted_key: str) -> float:
    try:
        parsed = float(raw)
    except ValueError as exc:
        raise ValueError(f"{dotted_key}: expected float, got {raw!r}") from exc
    if not math.isfinite(parsed) or parsed < 0:
        raise ValueError(f"{dotted_key}: expected >= 0, got {raw!r}")
    return parsed


def _parse_choice(raw: str, *, dotted_key: str, choices: tuple[str, ...]) -> str:
    value = raw.strip().lower()
    if value not in choices:
        raise ValueError(f"{dotted_key}: expected {'|'.join(choices)}, got {raw!r}")
    return value


def _parse_bool(raw: str, *, dotted_key: str) -> bool:
    normalized = raw.strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    raise ValueError(f"{dotted_key}: expected bool, got {raw!r}")


def _is_unset_token(raw: str) -> bool:
    return raw.strip().lower() in {"", "none", "null", "unset"}


def parse_optional_int_nonnegative(raw: str, *, dotted_key: str) -> int | None:
    if _is_unset_token(raw):
        return None
    return _parse_int_nonnegative(raw, dotted_key=dotted_key)


def parse_optional_bool(raw: str, *, dotted_key: str) -> bool | None:
    if _is_unset_token(raw):
        return None
    return _parse_bool(raw, dotted_key=dotted_key)


def parse_choice_value(raw: str, *, dotted_key: str) -> object:
    """Parse a categorical value against the single declared choice set.

    Both callers gate on key membership upstream: `parse_config_value` checks
    `dotted_key in _CHOICE_MAP`, and the endpoint path is gated by
    `_ENDPOINT_SETTABLE_FIELDS`. A missing entry is a caller bug, not user
    input, so a KeyError from the subscript is the honest failure.
    """
    return _parse_choice(raw, dotted_key=dotted_key, choices=_CHOICE_MAP[dotted_key])


def _validate_nonneg_int(dotted_key: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{dotted_key}: expected non-negative integer, got {value!r}")
    return value


def _validate_nonneg_float(dotted_key: str, value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError(f"{dotted_key}: expected non-negative number, got {value!r}")
    return float(value)


def _validate_bool(dotted_key: str, value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{dotted_key}: expected boolean, got {value!r}")
    return value


def _validate_str_tuple(dotted_key: str, value: object) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{dotted_key}: expected a list of strings, got {value!r}")
    return tuple(item.strip() for item in value if item.strip())


def _choice_validator(choices: tuple[str, ...]) -> Callable[[str, object], str]:
    label = "|".join(choice for choice in choices if choice)
    if "" in choices:
        label = f"{label} (or '')"

    def _validate(dotted_key: str, value: object) -> str:
        if not isinstance(value, str) or value not in choices:
            raise ValueError(f"{dotted_key}: expected {label}, got {value!r}")
        return value

    return _validate


_GENERATION_FIELD_SPECS: dict[str, tuple[bool, Callable[[str, object], object]]] = {
    "thinking_mode": (False, _choice_validator(_CHOICE_MAP["generation.thinking_mode"])),
    "thinking_budget_tokens": (False, _validate_nonneg_int),
    "max_tokens": (False, _validate_nonneg_int),
    "avoid_terms": (False, _validate_str_tuple),
    "max_retries": (False, _validate_nonneg_int),
    "retry_delay_s": (False, _validate_nonneg_float),
    "transport_mode": (False, _choice_validator(_CHOICE_MAP["generation.transport_mode"])),
    "id_slot": (True, _validate_nonneg_int),
    "cache_prompt": (True, _validate_bool),
    "effort": (False, _choice_validator(("", *_CHOICE_MAP["generation.effort"]))),
}


def validate_generation_values(
    values: object,
    *,
    scope: str,
    sparse: bool,
) -> dict[str, object]:
    """Validate and normalize a generation settings dict for global or overlay construction."""
    if not isinstance(values, dict):
        if sparse:
            return {}
        raise ValueError(f"{scope}: expected a table/mapping")
    unknown = [str(key) for key in values if key not in _GENERATION_FIELD_SPECS]
    if unknown:
        joined = ", ".join(f"{scope}.{key}" for key in unknown)
        raise ValueError(f"unknown generation key: {joined}")
    normalized: dict[str, object] = {}
    for key, value in values.items():
        allow_none, validator = _GENERATION_FIELD_SPECS[key]
        if value is None and (sparse or allow_none):
            normalized[key] = None
        else:
            normalized[key] = validator(f"{scope}.{key}", value)
    return normalized


_ENDPOINT_SETTABLE_FIELDS = {
    "base_url",
    "default_model",
    "api_key_source",
    "api_key_ref",
    "provider",
    "models",
    "notes",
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
    "rate_limit.min_interval_s",
    "rate_limit.requests_per_minute",
}


def endpoint_config_address(dotted_key: str) -> tuple[str, str] | None:
    prefix = "llm.endpoints."
    if dotted_key.startswith(prefix):
        tail = dotted_key.removeprefix(prefix)
        for field in sorted(_ENDPOINT_SETTABLE_FIELDS, key=len, reverse=True):
            if tail.endswith(f".{field}") and (endpoint_id := tail.removesuffix(f".{field}")):
                return endpoint_id, field
    return None


def endpoint_config_field(dotted_key: str) -> str | None:
    address = endpoint_config_address(dotted_key)
    return address[1] if address is not None else None


def config_key_parts(dotted_key: str) -> list[str]:
    if address := endpoint_config_address(dotted_key):
        endpoint_id, field = address
        return ["llm", "endpoints", endpoint_id, *field.split(".")]
    return dotted_key.split(".")


def _endpoint_rpm(raw: str, *, dotted_key: str) -> int | None:
    if _is_unset_token(raw):
        return None
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{dotted_key}: expected int") from exc
    if value <= 0:
        raise ValueError(f"{dotted_key}: expected > 0")
    return value


def _endpoint_list(raw: str, *, dotted_key: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


def _endpoint_api_key_source(raw: str, *, dotted_key: str) -> str:
    value = raw.strip().lower()
    if value not in {"env", "keyring"}:
        raise ValueError("endpoint api_key_source must be env|keyring")
    return value


_ENDPOINT_FIELD_PARSERS: dict[str, Callable[..., object]] = {
    "models": _endpoint_list,
    "api_key_source": _endpoint_api_key_source,
    "generation.thinking_budget_tokens": _parse_int_nonnegative,
    "generation.max_tokens": _parse_int_nonnegative,
    "generation.max_retries": _parse_int_nonnegative,
    "generation.retry_delay_s": _parse_float_nonnegative,
    "generation.avoid_terms": _endpoint_list,
    "generation.id_slot": parse_optional_int_nonnegative,
    "generation.cache_prompt": parse_optional_bool,
    "generation.thinking_mode": parse_choice_value,
    "generation.transport_mode": parse_choice_value,
    "generation.effort": parse_choice_value,
    "rate_limit.min_interval_s": _parse_float_nonnegative,
    "rate_limit.requests_per_minute": _endpoint_rpm,
}


def normalize_endpoint_set_value(field: str, raw_value: str) -> tuple[str, object]:
    if field not in _ENDPOINT_SETTABLE_FIELDS:
        allowed = "base_url|default_model|api_key_source|api_key_ref|provider|models|notes|generation.<trait>|rate_limit.<trait>"
        raise ValueError(f"endpoint field must be one of {allowed}")
    parser = _ENDPOINT_FIELD_PARSERS.get(field)
    return field, parser(raw_value, dotted_key=field) if parser else raw_value


def _parse_endpoint_catalog(raw: str, *, dotted_key: str) -> dict[str, object]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{dotted_key}: invalid JSON: {exc}") from exc
    if not isinstance(data, dict) or any(
        not key.strip() or key != key.strip() or not isinstance(item, dict)
        for key, item in data.items()
    ):
        raise ValueError(f"{dotted_key}: expected a JSON object keyed by endpoint ID")
    return data


def config_revert_hint(dotted_key: str, previous: object) -> str:
    if dotted_key == "llm.endpoints":
        return "Unset individual endpoint overrides with /config unset llm.endpoints.<id>.<field>."
    if endpoint_config_field(dotted_key) is not None:
        if previous is None:
            revert = f"/config unset {dotted_key}"
        else:
            value = (
                ",".join(map(str, previous))
                if isinstance(previous, (list, tuple))
                else str(previous)
            )
            revert = shlex.join(["/config", "set", dotted_key, value])
    elif (
        dotted_key
        in {
            "capability_advertisement.lane",
            "capability_advertisement.skill_allowlist",
            "capability_advertisement.skill_denylist",
            "capability_advertisement.native_tools",
        }
        and previous is None
    ):
        revert = f"/config unset {dotted_key}"
    elif isinstance(previous, (list, tuple)) and dotted_key in {
        "capability_advertisement.skill_allowlist",
        "capability_advertisement.skill_denylist",
        "capability_advertisement.native_tools",
    }:
        revert = f"/config set {dotted_key} {','.join(previous) or '[]'}"
    else:
        revert = f"/config set {dotted_key} {previous}"
    return f"Revert in-session with: {revert}"


def config_set_value(dotted_key: str, raw: str, effective: dict[str, object]) -> object:
    """Record an authored endpoint delta; other settings use the validated effective value."""
    return (
        _parse_endpoint_catalog(raw, dotted_key=dotted_key)
        if dotted_key == "llm.endpoints"
        else effective[dotted_key]
    )


def _parse_restoration_compactors(raw: str, *, dotted_key: str) -> dict[str, str]:
    text = raw.strip()
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{dotted_key}: invalid JSON: {exc}") from exc
        return {
            str(k).strip().lstrip(".").lower(): str(v).strip()
            for k, v in parsed.items()
            if str(k).strip().lstrip(".")
        }
    if "=" in text:
        ext, tmpl = text.split("=", 1)
        norm_ext = ext.strip().lstrip(".").lower()
        if not norm_ext:
            raise ValueError(f"{dotted_key}: expected non-empty extension before '='")
        return {norm_ext: tmpl.strip()}
    raise ValueError(f"{dotted_key}: expected '<ext>=<command>' or JSON object; or edit toas.toml")


_SCALAR_VALUE_PARSERS: dict[str, Callable[..., object]] = {
    "generation.thinking_budget_tokens": _parse_int_nonnegative,
    "generation.max_tokens": _parse_int_nonnegative,
    "generation.max_retries": _parse_int_nonnegative,
    "storage.hot_journal_limit_mb": _parse_int_nonnegative,
    "backend_startup.thinking_budget_tokens": _parse_int_nonnegative,
    "generation.retry_delay_s": _parse_float_nonnegative,
    "generation.id_slot": parse_optional_int_nonnegative,
    "generation.cache_prompt": parse_optional_bool,
    "llm.endpoints": _parse_endpoint_catalog,
}


def parse_config_value(
    dotted_key: str,
    raw: str,
    *,
    valid_keys: frozenset[str],
    operator_config_cls,
) -> object:
    """Parse a string value to the correct type for the given key."""
    if (endpoint_field := endpoint_config_field(dotted_key)) is not None:
        return normalize_endpoint_set_value(endpoint_field, raw)[1]
    if dotted_key == "llm.backends":
        raise ValueError(
            "llm.backends is legacy input; use /config endpoint ... or edit llm.endpoints"
        )
    if dotted_key not in valid_keys:
        raise ValueError(f"unknown config key: {dotted_key}")
    current = _field_default_for_key(dotted_key, operator_config_cls=operator_config_cls)

    if dotted_key == "generation.avoid_terms":
        return tuple(part.strip() for part in raw.split(",") if part.strip())
    if dotted_key == "runtime.python_runtime":
        return tuple(part for part in raw.split() if part)
    if dotted_key == "runtime.powershell_runtime":
        return tuple(part for part in raw.split() if part)
    if dotted_key == "runtime.shell_runtime":
        return tuple(shlex.split(raw))
    if dotted_key in _SCALAR_VALUE_PARSERS:
        return _SCALAR_VALUE_PARSERS[dotted_key](raw, dotted_key=dotted_key)
    if dotted_key.startswith("health_timing.") and dotted_key.endswith("_ms"):
        return _parse_int_nonnegative(raw, dotted_key=dotted_key)
    if dotted_key in {
        "llm.targets",
        "llm.effort_mappings",
        "llm.wire",
        "llm.wire.effort_mappings",
        "llm.wire.continuation.carriers",
        "llm.wire.user_agents",
        "llm.wire.native_lanes",
        "llm.wire.reasoning_roundtrip_destinations",
        "backend.managed_local",
        "spill.profiles",
    }:
        raise ValueError(f"{dotted_key} cannot be set via /config set; edit toas.toml")
    if dotted_key in {"llm.wire.continuation.strategy", "llm.wire.user_agent"}:
        from .config_llm import validate_user_agent
        from .runtime.continuation_affinity import validate_continuation_strategy

        parser = (
            validate_user_agent
            if dotted_key == "llm.wire.user_agent"
            else validate_continuation_strategy
        )
        return parser(raw, scope=dotted_key)
    if dotted_key in {"shell.allowed", "shell.allowed_commands"}:
        commands_value = normalize_shell_grants(
            tuple(part.strip() for part in raw.split(",") if part.strip())
        )
        if not commands_value:
            raise ValueError(f"{dotted_key}: expected comma-separated non-empty shell grants")
        return commands_value
    if dotted_key == "shell.assistant_timeout_s":
        return _parse_int_positive(raw, dotted_key=dotted_key)
    if dotted_key in {
        "capability_advertisement.skill_allowlist",
        "capability_advertisement.skill_denylist",
        "capability_advertisement.native_tools",
    }:
        return (
            ()
            if raw.strip() == "[]"
            else tuple(part.strip() for part in raw.split(",") if part.strip())
        )
    if dotted_key == "capability_advertisement.hidden_tools":
        return tuple(part.strip() for part in raw.split(",") if part.strip())
    if dotted_key == "prompt.constraints":
        return tuple(part.strip() for part in raw.split(",") if part.strip())
    if dotted_key == "workspace.readable_paths":
        return (
            ()
            if raw.strip() == "[]"
            else tuple(part.strip() for part in raw.split(",") if part.strip())
        )
    if dotted_key == "session.restoration_compactors":
        return _parse_restoration_compactors(raw, dotted_key=dotted_key)
    if dotted_key in {"spill.safety_brake_lines", "spill.safety_brake_bytes"}:
        return _parse_int_positive(raw, dotted_key=dotted_key)
    if dotted_key in {
        "spill.head_lines",
        "spill.tail_lines",
        "spill.threshold_lines",
        "spill.threshold_bytes",
        "spill.preview_lines",
        "spill.max_line_width",
        "spill.max_preview_bytes",
    }:
        return _parse_int_nonnegative(raw, dotted_key=dotted_key)

    if dotted_key in _CHOICE_MAP:
        return parse_choice_value(raw, dotted_key=dotted_key)
    if isinstance(current, bool):
        return _parse_bool(raw, dotted_key=dotted_key)
    return raw
