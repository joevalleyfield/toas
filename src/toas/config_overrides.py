from dataclasses import asdict

from . import config_llm
from .config_assets import apply_provider_profiles_to_llm
from .config_parsing import (
    ADVERTISEMENT_LANES,
    config_key_parts,
    endpoint_config_address,
    validate_generation_values,
    validate_llm_values,
)
from .generation_effort import merge_effort_mappings
from .shell_grants import normalize_shell_grants


def deep_merge(base: dict, override: dict) -> dict:
    result = dict(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _target_map(value: object) -> dict[str, dict]:
    if isinstance(value, dict):
        pairs = list(value.items())
    elif isinstance(value, (list, tuple)):
        pairs = [(item.get("id", ""), item) for item in value if isinstance(item, dict)]
    else:
        return {}
    return {
        str(key).strip(): dict(item)
        for key, item in pairs
        if str(key).strip() and isinstance(item, dict)
    }


def _merge_named_target_maps(base: object, override: object) -> object:
    if not isinstance(override, dict):
        return override
    merged = _target_map(base)
    for target_id, item in override.items():
        normalized_id = str(target_id).strip()
        if not normalized_id or not isinstance(item, dict):
            continue
        if item.get("__op__") == "unset":
            merged.pop(normalized_id, None)
            continue
        if normalized_id in merged and item.get("__op__") != "replace":
            merged[normalized_id] = deep_merge(merged[normalized_id], item)
        else:
            merged[normalized_id] = dict(item)
    return merged


def endpoint_snapshot_map(value: list | tuple) -> dict:
    """Represent a legacy replacement catalog using the keyed table format."""
    return {
        "__replace__": True,
        **{
            endpoint_id: {key: item[key] for key in item if key != "id"}
            for endpoint_id, item in _target_map(value).items()
        },
    }


def merge_config_updates(base: dict, update: dict) -> dict:
    """Accumulate sparse endpoint edits without reinterpreting historical snapshots."""
    merged = deep_merge(base, update)
    incoming = _as_dict(update.get("llm")).get("endpoints")
    if not isinstance(incoming, dict):
        return merged
    if incoming.get("__replace__") is True:
        merged["llm"]["endpoints"] = incoming
        return merged
    prior = _as_dict(base.get("llm")).get("endpoints", {})
    if isinstance(prior, (list, tuple)):
        prior = endpoint_snapshot_map(prior)
    endpoints = dict(prior)
    for endpoint_id, edit in _target_map(incoming).items():
        previous = _as_dict(endpoints.get(endpoint_id))
        if previous.get("__op__") == "unset":
            edit = {"__op__": "replace", **edit}
        if edit.get("__op__") in {"unset", "replace"}:
            endpoints[endpoint_id] = dict(edit)
        else:
            endpoints[endpoint_id] = deep_merge(previous, edit)
    merged["llm"]["endpoints"] = endpoints
    return merged


def deep_delete(base: dict, dotted_key: str) -> dict:
    parts = config_key_parts(dotted_key)

    result = dict(base)
    stack: list[tuple[dict, str]] = []
    current = result
    for part in parts[:-1]:
        value = current.get(part)
        if not isinstance(value, dict):
            return result
        stack.append((current, part))
        current = dict(value)
        stack[-1][0][part] = current

    current.pop(parts[-1], None)
    for parent, part in reversed(stack):
        child = parent.get(part)
        if isinstance(child, dict) and not child:
            parent.pop(part, None)
    return result


def delete_config_override(base: dict, dotted_key: str) -> dict:
    """Relinquish one override, including fields carried by an old snapshot."""
    address = endpoint_config_address(dotted_key)
    if address is None:
        return deep_delete(base, dotted_key)
    endpoints = _as_dict(base.get("llm")).get("endpoints", {})
    if isinstance(endpoints, (list, tuple)):
        endpoints = endpoint_snapshot_map(endpoints)
        base = deep_merge(base, {"llm": {"endpoints": endpoints}})
    endpoint_id, field = address
    prior = _as_dict(endpoints.get(endpoint_id))
    if prior and (endpoints.get("__replace__") is True or prior.get("__op__") == "replace"):
        # The rest of a historical snapshot still has replacement semantics.
        inherited = sorted(set(prior.get("__inherit__", [])) | {field})
        remaining = deep_delete(base, dotted_key)
        return deep_merge(
            remaining, {"llm": {"endpoints": {endpoint_id: {"__inherit__": inherited}}}}
        )
    return deep_delete(base, dotted_key)


def _inherit_snapshot_fields(item: dict, baseline: dict) -> dict:
    result = dict(item)
    for dotted_field in item.get("__inherit__", []):
        prefix, _, field = dotted_field.partition(".")
        if field:
            inherited = _as_dict(baseline.get(prefix))
            if field in inherited:
                result[prefix] = {field: inherited[field], **_as_dict(result.get(prefix))}
        elif prefix in baseline:
            result.setdefault(prefix, baseline[prefix])
    return result


def _as_dict(val: object) -> dict:
    return val if isinstance(val, dict) else {}


def _build_llm_policy(config, llm_values: dict, nested_llm_input: object, *, classes):
    from .runtime.continuation_affinity import (
        merge_continuation_carriers,
        validate_continuation_strategy,
    )

    raw_in = _as_dict(nested_llm_input)
    endpoint_profiles, base_carriers, base_user_agents = apply_provider_profiles_to_llm(
        config, llm_values, raw_in
    )
    merged_wire = _as_dict(llm_values.get("wire"))
    wire_in = _as_dict(raw_in.get("wire"))
    cont_in = _as_dict(wire_in.get("continuation")) or _as_dict(raw_in.get("continuation"))
    strategy_raw = cont_in.get(
        "strategy",
        _as_dict(merged_wire.get("continuation")).get("strategy", config.llm.continuation.strategy),
    )
    user_agent_raw = wire_in.get(
        "user_agent",
        merged_wire.get("user_agent", config.llm.wire.user_agent),
    )
    llm_values["wire"] = classes["LLMWirePolicy"](
        effort_mappings=merge_effort_mappings(
            config.llm.effort_mappings,
            wire_in.get("effort_mappings", raw_in.get("effort_mappings", {})),
        ),
        continuation=classes["LLMContinuationPolicy"](
            strategy=validate_continuation_strategy(
                strategy_raw, scope="llm.wire.continuation.strategy"
            ),
            carriers=merge_continuation_carriers(base_carriers, cont_in.get("carriers")),
        ),
        endpoint_profiles=endpoint_profiles,
        user_agent=config_llm.validate_user_agent(user_agent_raw, scope="llm.wire.user_agent"),
        user_agents=config_llm.merge_user_agents(base_user_agents, wire_in.get("user_agents")),
        native_lanes=config_llm.validate_native_lanes(merged_wire.get("native_lanes", {})),
        reasoning_roundtrip_destinations=config_llm.validate_reasoning_destinations(
            merged_wire.get("reasoning_roundtrip_destinations", ())
        ),
    )
    return classes["LLMPolicy"](**validate_llm_values(llm_values, classes["LLMPolicy"]))


def _build_backend_policy(backend_values: dict, *, classes):
    managed_values = dict(backend_values.get("managed_local", {}))
    command_raw = managed_values.get("command", ())
    if isinstance(command_raw, list):
        managed_values["command"] = tuple(str(part) for part in command_raw if str(part))
    env_raw = managed_values.get("env", ())
    env_pairs: list[tuple[str, str]] = []
    if isinstance(env_raw, dict):
        env_pairs = [(str(k).strip(), str(v)) for k, v in env_raw.items() if str(k).strip()]
    elif isinstance(env_raw, list):
        env_pairs = [
            (str(item[0]).strip(), str(item[1]))
            for item in env_raw
            if isinstance(item, (tuple, list)) and len(item) == 2 and str(item[0]).strip()
        ]
    managed_values["env"] = tuple(env_pairs)
    backend_values["managed_local"] = classes["BackendManagedLocalPolicy"](**managed_values)
    return classes["BackendPolicy"](**backend_values)


def _validate_keyed_endpoint_edits(edits: dict) -> None:
    for endpoint_id, fields in edits.items():
        if endpoint_id == "__replace__" and fields is True:
            continue
        if (
            not isinstance(endpoint_id, str)
            or not endpoint_id.strip()
            or endpoint_id.strip() != endpoint_id
            or not isinstance(fields, dict)
        ):
            raise ValueError("llm.endpoints: expected non-empty endpoint IDs mapped to tables")
        if fields.get("__op__") not in {None, "replace", "unset"}:
            raise ValueError(f"endpoint {endpoint_id}: expected __op__ = replace or unset")


def _merge_llm_catalogs(config, base_llm: dict, nested_llm: dict) -> dict:
    result = dict(nested_llm)
    if "targets" in result:
        result["targets"] = _merge_named_target_maps(base_llm["targets"], result["targets"])
    if isinstance(result.get("endpoints"), dict):
        base_endpoints = _target_map(base_llm["endpoints"])
        for endpoint_id, profile in config.llm.wire.endpoint_profiles.items():
            base_endpoints[endpoint_id]["profile"] = profile
        edits = result["endpoints"]
        _validate_keyed_endpoint_edits(edits)
        endpoints = _merge_named_target_maps(
            {} if edits.get("__replace__") is True else base_endpoints, edits
        )
        entries = [
            dict(
                _inherit_snapshot_fields(item, base_endpoints.get(endpoint_id, {})), id=endpoint_id
            )
            for endpoint_id, item in _target_map(endpoints).items()
        ]
        for item in entries:
            if not str(item.get("base_url") or "").strip() and "base_url" not in item.get(
                "__inherit__", []
            ):
                raise ValueError(f"endpoint {item['id']}: base_url is required")
        result["endpoints"] = [item for item in entries if str(item.get("base_url") or "").strip()]
    return result


# fmt: off
_SIMPLE_SECTIONS = (
    ("extraction", "ExtractionPolicy"), ("runtime", "RuntimePolicy"),
    ("health_timing", "HealthTimingPolicy"), ("storage", "StoragePolicy"),
    ("tool_writes", "ToolWritePolicy"), ("backend_startup", "BackendStartupPolicy"),
    ("diagnostics", "DiagnosticsPolicy"),
)
# fmt: on


def _str_tuple(raw: object, *, strip: bool = True) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(s for item in raw if (s := (str(item).strip() if strip else str(item))))


def _build_endpoint_rate_limit(item: dict, *, classes) -> object:
    rl = _as_dict(item.get("rate_limit"))
    try:
        min_interval_s = (
            float(rl["min_interval_s"]) if rl.get("min_interval_s") is not None else 0.0
        )
    except (ValueError, TypeError):
        min_interval_s = 0.0
    rpm_raw, rpm = rl.get("requests_per_minute"), None
    if rpm_raw is not None and str(rpm_raw).strip().lower() not in {"", "none", "null", "unset"}:
        try:
            rpm = int(rpm_raw)
        except (ValueError, TypeError):
            rpm = None
    return classes["EndpointRateLimitPolicy"](
        min_interval_s=min_interval_s, requests_per_minute=rpm
    )


def _build_endpoint_entry(item: object, *, classes) -> object | None:
    if isinstance(item, classes["EndpointCatalogEntry"]):
        return item
    if not isinstance(item, dict):
        return None
    endpoint_id = str(item.get("id", "")).strip()
    base_url = str(item.get("base_url", "")).strip()
    if not endpoint_id or not base_url:
        return None
    api_key_source = str(item.get("api_key_source", "env")).strip().lower() or "env"
    if api_key_source not in {"env", "keyring"}:
        api_key_source = "env"
    observations_raw = item.get("model_observations", ())
    observations = tuple(
        classes["EndpointModelObservation"](
            id=obs_id, last_seen=str(obs.get("last_seen", "")).strip()
        )
        for obs in (observations_raw if isinstance(observations_raw, (list, tuple)) else ())
        if isinstance(obs, dict) and (obs_id := str(obs.get("id", "")).strip())
    )
    gen_values = validate_generation_values(
        item.get("generation", {}), scope=f"llm.endpoints.{endpoint_id}.generation", sparse=True
    )
    return classes["EndpointCatalogEntry"](
        id=endpoint_id,
        base_url=base_url,
        default_model=str(item.get("default_model", item.get("model", ""))).strip(),
        models=_str_tuple(item.get("models", ())),
        api_key_source=api_key_source,
        api_key_ref=str(item.get("api_key_ref", "TOAS_LLM_API_KEY")).strip() or "TOAS_LLM_API_KEY",
        provider=str(item.get("provider", "")).strip().lower(),
        generation=classes["TargetGenerationOverrides"](**gen_values),
        rate_limit=_build_endpoint_rate_limit(item, classes=classes),
        tags=_str_tuple(item.get("tags", ())),
        notes=str(item.get("notes", "")).strip(),
        models_last_refreshed_at=str(item.get("models_last_refreshed_at", "")).strip(),
        model_observations=observations,
    )


def _build_target_entries(raw_targets: object, *, classes) -> tuple[object, ...]:
    return tuple(
        classes["TargetCatalogEntry"](
            id=target_id,
            endpoint=str(item.get("endpoint", "")).strip(),
            model=str(item.get("model", "")).strip(),
            generation=classes["TargetGenerationOverrides"](
                **validate_generation_values(
                    item.get("generation", {}),
                    scope=f"llm.targets.{target_id}.generation",
                    sparse=True,
                )
            ),
            tags=_str_tuple(item.get("tags", ())),
            notes=str(item.get("notes", "")).strip(),
        )
        for target_id, item in _target_map(raw_targets).items()
    )


def _build_llm_section(config, nested_llm_raw: object, *, classes) -> object:
    base_llm = asdict(config.llm)
    nested_llm_input = (
        _merge_llm_catalogs(config, base_llm, nested_llm_raw)
        if isinstance(nested_llm_raw, dict)
        else nested_llm_raw
    )
    llm_values = dict(
        deep_merge(base_llm, nested_llm_input) if isinstance(nested_llm_input, dict) else base_llm
    )
    legacy_endpoints = llm_values.pop("backends", None)
    if legacy_endpoints is not None and not (
        isinstance(nested_llm_input, dict) and "endpoints" in nested_llm_input
    ):
        llm_values["endpoints"] = legacy_endpoints

    raw_ep = llm_values.get("endpoints", ())
    ep_iter = raw_ep if isinstance(raw_ep, (list, tuple)) else ()
    llm_values["endpoints"] = tuple(
        e for item in ep_iter if (e := _build_endpoint_entry(item, classes=classes)) is not None
    )
    llm_values["targets"] = _build_target_entries(llm_values.get("targets", {}), classes=classes)
    return _build_llm_policy(config, llm_values, nested_llm_input, classes=classes)


def _build_shell_environment(env_values: dict, *, classes) -> object:
    prof_cls, bind_cls = (
        classes.get("EnvironmentProfile", ()),
        classes.get("RuntimeEnvironmentBinding", ()),
    )
    profiles = []
    for item in raw if isinstance((raw := env_values.get("profiles", ())), (list, tuple)) else ():
        if isinstance(item, prof_cls):
            profiles.append(item)
        elif isinstance(item, dict) and (name := str(item.get("name", "")).strip()):
            rv = item.get("variables", {})
            variables = (
                tuple((str(k), str(v)) for k, v in rv.items())
                if isinstance(rv, dict)
                else tuple(
                    (str(p[0]), str(p[1]))
                    for p in rv
                    if isinstance(p, (list, tuple)) and len(p) == 2
                )
            )
            profiles.append(
                classes["EnvironmentProfile"](
                    name=name,
                    variables=variables,
                    path_prepend=_str_tuple(item.get("path_prepend", ()), strip=False),
                    path_append=_str_tuple(item.get("path_append", ()), strip=False),
                )
            )
    bindings = []
    for item in raw if isinstance((raw := env_values.get("bindings", ())), (list, tuple)) else ():
        if isinstance(item, bind_cls):
            bindings.append(item)
        elif (
            isinstance(item, dict)
            and (sel := str(item.get("selector", "")).strip())
            and (prof := str(item.get("profile", "")).strip())
        ):
            bindings.append(
                classes["RuntimeEnvironmentBinding"](
                    selector=sel,
                    profile=prof,
                    mode=str(item.get("mode", "merge")).strip().lower() or "merge",
                )
            )
    env_values["profiles"], env_values["bindings"] = tuple(profiles), tuple(bindings)
    return classes["EnvironmentPolicy"](**env_values)


def _build_shell_section(config_shell, nested_shell: object, edits: object, *, classes) -> object:
    base_shell = asdict(config_shell)
    if isinstance(nested_shell, dict):
        if "allowed" in nested_shell:
            nested_shell = dict(nested_shell)
            nested_shell.setdefault("allowed_commands", nested_shell.pop("allowed"))
        shell_values = deep_merge(base_shell, nested_shell)
    else:
        shell_values = base_shell
    if isinstance(shell_values.get("allowed_commands"), list):
        shell_values["allowed_commands"] = normalize_shell_grants(
            _str_tuple(shell_values["allowed_commands"])
        )
    if isinstance(edits, dict):
        allowed = set(shell_values["allowed_commands"])
        allowed.difference_update(normalize_shell_grants(edits.get("remove", ())))
        allowed.update(normalize_shell_grants(edits.get("add", ())))
        shell_values["allowed_commands"] = tuple(sorted(allowed))
    shell_values["environment"] = _build_shell_environment(
        dict(shell_values.get("environment", {})), classes=classes
    )
    return classes["ShellPolicy"](**shell_values)


def _build_capability_advertisement_section(config_adv, nested_adv: dict, *, classes) -> object:
    adv = deep_merge(asdict(config_adv), nested_adv)
    if not isinstance(adv["native_echo"], bool):
        raise ValueError("capability_advertisement.native_echo: expected a boolean")
    if adv["lane"] is not None and adv["lane"] not in ADVERTISEMENT_LANES:
        raise ValueError("capability_advertisement.lane: expected text-callable, native, or none")
    for key, nullable, noun in (
        ("native_tools", True, "tool names"),
        ("skill_allowlist", True, "skill names"),
        ("skill_denylist", False, "skill names"),
    ):
        values = adv[key]
        if nullable and values is None:
            continue
        if not isinstance(values, (list, tuple)) or not all(isinstance(n, str) for n in values):
            raise ValueError(f"capability_advertisement.{key}: expected a list of {noun}")
        adv[key] = tuple(values)
    return classes["CapabilityAdvertisementPolicy"](**adv)


def _build_spill_section(config_spill, nested_spill: dict, *, classes) -> object:
    spill_values = deep_merge(asdict(config_spill), nested_spill)
    raw = spill_values.get("profiles", {})
    if isinstance(raw, dict):
        profiles = {
            str(n): p
            if isinstance(p, classes.get("SpillProfile", ()))
            else classes["SpillProfile"](**p)
            for n, p in raw.items()
            if isinstance(p, (dict, classes.get("SpillProfile", ())))
        }
        if profiles:
            spill_values["profiles"] = profiles
    return classes["SpillPolicy"](**spill_values)


def apply_overrides(config, nested: dict, *, classes) -> object:
    """Merge a nested override dict onto an existing config, returning a new instance."""
    kwargs: dict[str, object] = {
        sec: (
            classes[cls_name](**deep_merge(asdict(getattr(config, sec)), nested[sec]))
            if sec in nested
            else getattr(config, sec)
        )
        for sec, cls_name in _SIMPLE_SECTIONS
    }
    if "generation" in nested:
        gen_in = nested["generation"]
        merged_gen = (
            deep_merge(asdict(config.generation), gen_in) if isinstance(gen_in, dict) else gen_in
        )
        kwargs["generation"] = classes["GenerationPolicy"](
            **validate_generation_values(merged_gen, scope="generation", sparse=False)
        )
    else:
        kwargs["generation"] = config.generation
    kwargs["llm"] = (
        _build_llm_section(config, nested["llm"], classes=classes)
        if "llm" in nested
        else config.llm
    )
    kwargs["shell"] = (
        _build_shell_section(
            config.shell, nested.get("shell"), nested.get("shell_grants"), classes=classes
        )
        if ("shell" in nested or "shell_grants" in nested)
        else config.shell
    )
    kwargs["capability_advertisement"] = (
        _build_capability_advertisement_section(
            config.capability_advertisement, nested["capability_advertisement"], classes=classes
        )
        if "capability_advertisement" in nested
        else config.capability_advertisement
    )
    kwargs["prompt"] = (
        classes["PromptPolicy"](
            **{
                **(pv := deep_merge(asdict(config.prompt), nested["prompt"])),
                "constraints": tuple(pv["constraints"]),
            }
        )
        if "prompt" in nested
        else config.prompt
    )
    if "session" in nested:
        sv = deep_merge(asdict(config.session), nested["session"])
        if isinstance((rc := sv.get("restoration_compactors")), dict):
            sv["restoration_compactors"] = {
                kc: str(v).strip()
                for k, v in rc.items()
                if (kc := str(k).strip().lstrip(".").lower())
            }
        kwargs["session"] = classes["SessionPolicy"](**sv)
    else:
        kwargs["session"] = config.session
    kwargs["backend"] = (
        _build_backend_policy(
            deep_merge(asdict(config.backend), nested["backend"]), classes=classes
        )
        if "backend" in nested
        else config.backend
    )
    if "SpillPolicy" in classes:
        kwargs["spill"] = (
            _build_spill_section(config.spill, nested["spill"], classes=classes)
            if "spill" in nested
            else config.spill
        )
    if "WorkspacePolicy" in classes:
        if "workspace" in nested:
            ws = deep_merge(asdict(config.workspace), nested["workspace"])
            if isinstance(ws.get("readable_paths"), list):
                ws["readable_paths"] = _str_tuple(ws["readable_paths"])
            kwargs["workspace"] = classes["WorkspacePolicy"](**ws)
        else:
            kwargs["workspace"] = config.workspace
    return classes["OperatorConfig"](**kwargs)
