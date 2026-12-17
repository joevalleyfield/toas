from dataclasses import asdict

from .config_assets import apply_provider_profiles_to_llm
from .config_llm import merge_user_agents, validate_user_agent
from .config_parsing import (
    ADVERTISEMENT_LANES,
    REASONING_ROUNDTRIP_MODES,
    validate_generation_values,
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
        return {
            str(target_id).strip(): dict(item)
            for target_id, item in value.items()
            if str(target_id).strip() and isinstance(item, dict)
        }
    if isinstance(value, (list, tuple)):
        return {
            str(item.get("id", "")).strip(): dict(item)
            for item in value
            if isinstance(item, dict) and str(item.get("id", "")).strip()
        }
    return {}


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
        if normalized_id in merged:
            merged[normalized_id] = deep_merge(merged[normalized_id], item)
        else:
            merged[normalized_id] = dict(item)
    return merged


def _as_dict(val: object) -> dict:
    return val if isinstance(val, dict) else {}


def _build_llm_policy(config, llm_values: dict, nested_llm_input: object, *, classes):
    from .runtime.continuation_affinity import (
        merge_continuation_carriers,
        validate_continuation_strategy,
    )

    raw_in = _as_dict(nested_llm_input)
    endpoint_profiles, base_carriers, base_user_agents = apply_provider_profiles_to_llm(config, llm_values, raw_in)
    wire_in = _as_dict(raw_in.get("wire"))
    cont_in = _as_dict(wire_in.get("continuation")) or _as_dict(raw_in.get("continuation"))
    strategy_raw = cont_in.get(
        "strategy",
        _as_dict(_as_dict(llm_values.get("wire")).get("continuation")).get("strategy", config.llm.continuation.strategy),
    )
    user_agent_raw = wire_in.get(
        "user_agent",
        _as_dict(llm_values.get("wire")).get("user_agent", config.llm.wire.user_agent),
    )
    llm_values["wire"] = classes["LLMWirePolicy"](
        effort_mappings=merge_effort_mappings(
            config.llm.effort_mappings,
            wire_in.get("effort_mappings", raw_in.get("effort_mappings", {})),
        ),
        continuation=classes["LLMContinuationPolicy"](
            strategy=validate_continuation_strategy(strategy_raw, scope="llm.wire.continuation.strategy"),
            carriers=merge_continuation_carriers(base_carriers, cont_in.get("carriers")),
        ),
        endpoint_profiles=endpoint_profiles,
        user_agent=validate_user_agent(user_agent_raw, scope="llm.wire.user_agent"),
        user_agents=merge_user_agents(base_user_agents, wire_in.get("user_agents")),
    )
    roundtrip = llm_values.get("reasoning_roundtrip", "off")
    if roundtrip not in REASONING_ROUNDTRIP_MODES:
        raise ValueError(f"llm.reasoning_roundtrip: expected {'|'.join(REASONING_ROUNDTRIP_MODES)}, got {roundtrip!r}")
    return classes["LLMPolicy"](**{k: v for k, v in llm_values.items() if k not in {"models", "effort_mappings", "continuation"}})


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


def apply_overrides(config, nested: dict, *, classes) -> object:
    """Merge a nested override dict onto an existing config, returning a new instance."""
    base = asdict(config)
    nested = dict(nested)
    nested_llm = nested.get("llm")
    if isinstance(nested_llm, dict) and "targets" in nested_llm:
        nested_llm = dict(nested_llm)
        nested_llm["targets"] = _merge_named_target_maps(base.get("llm", {}).get("targets", []), nested_llm["targets"])
        nested["llm"] = nested_llm
    nested_shell = nested.get("shell")
    if isinstance(nested_shell, dict) and "allowed" in nested_shell:
        nested_shell = dict(nested_shell)
        nested_shell.setdefault("allowed_commands", nested_shell.pop("allowed"))
        nested["shell"] = nested_shell
    merged = deep_merge(base, nested)
    extraction = classes["ExtractionPolicy"](**merged.get("extraction", {}))
    generation_values = validate_generation_values(
        merged.get("generation", {}),
        scope="generation",
        sparse=False,
    )
    generation = classes["GenerationPolicy"](**generation_values)

    llm_values = dict(merged.get("llm", {}))
    legacy_endpoints = llm_values.pop("backends", None)
    nested_llm_input = nested.get("llm")
    if legacy_endpoints is not None and not (isinstance(nested_llm_input, dict) and "endpoints" in nested_llm_input):
        llm_values["endpoints"] = legacy_endpoints

    endpoint_entries: list[object] = []
    raw_endpoints = llm_values.get("endpoints", [])
    if isinstance(raw_endpoints, tuple):
        raw_endpoints = list(raw_endpoints)
    if isinstance(raw_endpoints, list):
        for item in raw_endpoints:
            if isinstance(item, classes["EndpointCatalogEntry"]):
                endpoint_entries.append(item)
                continue
            if not isinstance(item, dict):
                continue
            endpoint_id = str(item.get("id", "")).strip()
            base_url = str(item.get("base_url", "")).strip()
            if not endpoint_id or not base_url:
                continue
            default_model = str(item.get("default_model", item.get("model", ""))).strip()
            models_raw = item.get("models", ())
            if isinstance(models_raw, (list, tuple)):
                models = tuple(str(model_id).strip() for model_id in models_raw if str(model_id).strip())
            else:
                models = ()
            api_key_source = str(item.get("api_key_source", "env")).strip().lower() or "env"
            if api_key_source not in {"env", "keyring"}:
                api_key_source = "env"
            api_key_ref = str(item.get("api_key_ref", "TOAS_LLM_API_KEY")).strip() or "TOAS_LLM_API_KEY"
            provider = str(item.get("provider", "")).strip().lower()
            tags_raw = item.get("tags", ())
            if isinstance(tags_raw, (list, tuple)):
                tags = tuple(str(tag).strip() for tag in tags_raw if str(tag).strip())
            else:
                tags = ()
            notes = str(item.get("notes", "")).strip()
            models_last_refreshed_at = str(item.get("models_last_refreshed_at", "")).strip()
            observations_raw = item.get("model_observations", ())
            observations = []
            if isinstance(observations_raw, (list, tuple)):
                for observation in observations_raw:
                    if not isinstance(observation, dict):
                        continue
                    observation_id = str(observation.get("id", "")).strip()
                    if observation_id:
                        observations.append(
                            classes["EndpointModelObservation"](
                                id=observation_id,
                                last_seen=str(observation.get("last_seen", "")).strip(),
                            )
                        )
            endpoint_generation_values = validate_generation_values(
                item.get("generation", {}),
                scope=f"llm.endpoints.{endpoint_id}.generation",
                sparse=True,
            )
            endpoint_generation = classes["TargetGenerationOverrides"](**endpoint_generation_values)

            rate_limit_values = item.get("rate_limit", {})
            if not isinstance(rate_limit_values, dict):
                rate_limit_values = {}
            min_interval_raw = rate_limit_values.get("min_interval_s", 0.0)
            try:
                min_interval_s = float(min_interval_raw) if min_interval_raw is not None else 0.0
            except (ValueError, TypeError):
                min_interval_s = 0.0
            rpm_raw = rate_limit_values.get("requests_per_minute")
            rpm = None
            if rpm_raw is not None and str(rpm_raw).strip().lower() not in {"", "none", "null", "unset"}:
                try:
                    rpm = int(rpm_raw)
                except (ValueError, TypeError):
                    rpm = None
            rate_limit = classes["EndpointRateLimitPolicy"](min_interval_s=min_interval_s, requests_per_minute=rpm)

            endpoint_entries.append(
                classes["EndpointCatalogEntry"](
                    id=endpoint_id,
                    base_url=base_url,
                    default_model=default_model,
                    models=models,
                    api_key_source=api_key_source,
                    api_key_ref=api_key_ref,
                    provider=provider,
                    generation=endpoint_generation,
                    rate_limit=rate_limit,
                    tags=tags,
                    notes=notes,
                    models_last_refreshed_at=models_last_refreshed_at,
                    model_observations=tuple(observations),
                )
            )
    llm_values["endpoints"] = tuple(endpoint_entries)

    target_entries: list[object] = []
    raw_targets = llm_values.get("targets", {})
    for target_id, item in _target_map(raw_targets).items():
        target_generation_values = validate_generation_values(
            item.get("generation", {}),
            scope=f"llm.targets.{target_id}.generation",
            sparse=True,
        )
        target_generation = classes["TargetGenerationOverrides"](**target_generation_values)
        tags_raw = item.get("tags", ())
        tags = tuple(str(tag).strip() for tag in tags_raw if str(tag).strip()) if isinstance(tags_raw, (list, tuple)) else ()
        target_entries.append(
            classes["TargetCatalogEntry"](
                id=target_id,
                endpoint=str(item.get("endpoint", "")).strip(),
                model=str(item.get("model", "")).strip(),
                generation=target_generation,
                tags=tags,
                notes=str(item.get("notes", "")).strip(),
            )
        )
    llm_values["targets"] = tuple(target_entries)
    llm = _build_llm_policy(config, llm_values, nested_llm_input, classes=classes)
    runtime = classes["RuntimePolicy"](**merged.get("runtime", {}))
    storage = classes["StoragePolicy"](**merged.get("storage", {}))

    shell_values = merged.get("shell", {})
    shell_values = dict(shell_values)
    if isinstance(shell_values.get("allowed_commands"), list):
        shell_values = dict(shell_values)
        shell_values["allowed_commands"] = normalize_shell_grants(
            tuple(str(item).strip() for item in shell_values["allowed_commands"] if str(item).strip())
        )
    if (edits := nested.get("shell_grants")) is not None:
        allowed = set(shell_values["allowed_commands"])
        allowed.difference_update(normalize_shell_grants(edits.get("remove", ())))
        allowed.update(normalize_shell_grants(edits.get("add", ())))
        shell_values["allowed_commands"] = tuple(sorted(allowed))
    environment_values = dict(shell_values.get("environment", {}))
    raw_profiles = environment_values.get("profiles", ())
    profiles = []
    for item in raw_profiles if isinstance(raw_profiles, (list, tuple)) else ():
        if isinstance(item, classes.get("EnvironmentProfile", ())):
            profiles.append(item)
            continue
        if not isinstance(item, dict) or not str(item.get("name", "")).strip():
            continue
        variables = item.get("variables", {})
        if isinstance(variables, dict):
            variables = tuple((str(k), str(v)) for k, v in variables.items())
        else:
            variables = tuple((str(pair[0]), str(pair[1])) for pair in variables if isinstance(pair, (list, tuple)) and len(pair) == 2)
        profiles.append(classes["EnvironmentProfile"](
            name=str(item["name"]).strip(),
            variables=variables,
            path_prepend=tuple(str(value) for value in item.get("path_prepend", ()) if str(value)),
            path_append=tuple(str(value) for value in item.get("path_append", ()) if str(value)),
        ))
    raw_bindings = environment_values.get("bindings", ())
    bindings = []
    for item in raw_bindings if isinstance(raw_bindings, (list, tuple)) else ():
        if isinstance(item, classes.get("RuntimeEnvironmentBinding", ())):
            bindings.append(item)
            continue
        if not isinstance(item, dict) or not str(item.get("selector", "")).strip() or not str(item.get("profile", "")).strip():
            continue
        bindings.append(classes["RuntimeEnvironmentBinding"](
            selector=str(item["selector"]).strip(),
            profile=str(item["profile"]).strip(),
            mode=str(item.get("mode", "merge")).strip().lower() or "merge",
        ))
    environment_values["profiles"] = tuple(profiles)
    environment_values["bindings"] = tuple(bindings)
    shell_values["environment"] = classes["EnvironmentPolicy"](**environment_values)
    shell = classes["ShellPolicy"](**shell_values)

    advertisement_values = dict(merged.get("capability_advertisement", {}))
    if not isinstance(advertisement_values["native_echo"], bool):
        raise ValueError("capability_advertisement.native_echo: expected a boolean")
    lane = advertisement_values["lane"]
    if lane is not None and lane not in ADVERTISEMENT_LANES:
        raise ValueError("capability_advertisement.lane: expected text-callable, native, or none")
    native_tools = advertisement_values["native_tools"]
    if native_tools is not None:
        if not isinstance(native_tools, (list, tuple)) or not all(isinstance(name, str) for name in native_tools):
            raise ValueError("capability_advertisement.native_tools: expected a list of tool names")
        advertisement_values["native_tools"] = tuple(native_tools)
    for key in ("skill_allowlist", "skill_denylist"):
        values = advertisement_values[key]
        if key == "skill_allowlist" and values is None:
            continue
        if not isinstance(values, (list, tuple)) or not all(isinstance(name, str) for name in values):
            raise ValueError(f"capability_advertisement.{key}: expected a list of skill names")
        advertisement_values[key] = tuple(values)
    capability_advertisement = classes["CapabilityAdvertisementPolicy"](**advertisement_values)
    prompt_values = dict(merged["prompt"])
    prompt_values["constraints"] = tuple(prompt_values["constraints"])
    prompt = classes["PromptPolicy"](**prompt_values)
    session_values = dict(merged.get("session", {}))
    raw_compactors = session_values.get("restoration_compactors")
    if isinstance(raw_compactors, dict):
        session_values["restoration_compactors"] = {
            str(k).strip().lstrip(".").lower(): str(v).strip()
            for k, v in raw_compactors.items()
            if str(k).strip().lstrip(".")
        }
    session = classes["SessionPolicy"](**session_values)
    tool_writes = classes["ToolWritePolicy"](**merged.get("tool_writes", {}))
    backend_startup = classes["BackendStartupPolicy"](**merged.get("backend_startup", {}))
    backend = _build_backend_policy(dict(merged.get("backend", {})), classes=classes)
    diagnostics = classes["DiagnosticsPolicy"](**merged.get("diagnostics", {}))

    spill_values = dict(merged.get("spill", {}))
    raw_spill_profiles = spill_values.get("profiles", {})
    spill_profiles = {}
    if isinstance(raw_spill_profiles, dict):
        for name, prof in raw_spill_profiles.items():
            if isinstance(prof, classes.get("SpillProfile", ())):
                spill_profiles[str(name)] = prof
            elif isinstance(prof, dict):
                spill_profiles[str(name)] = classes["SpillProfile"](**prof)
    if spill_profiles:
        spill_values["profiles"] = spill_profiles
    spill = classes["SpillPolicy"](**spill_values) if "SpillPolicy" in classes else None

    workspace_values = dict(merged.get("workspace", {}))
    if isinstance(workspace_values.get("readable_paths"), list):
        workspace_values["readable_paths"] = tuple(
            str(item).strip() for item in workspace_values["readable_paths"] if str(item).strip()
        )
    workspace = classes["WorkspacePolicy"](**workspace_values) if "WorkspacePolicy" in classes else None

    kwargs: dict[str, object] = {
        "extraction": extraction,
        "generation": generation,
        "llm": llm,
        "runtime": runtime,
        "storage": storage,
        "shell": shell,
        "capability_advertisement": capability_advertisement,
        "prompt": prompt,
        "session": session,
        "tool_writes": tool_writes,
        "backend_startup": backend_startup,
        "backend": backend,
        "diagnostics": diagnostics,
    }
    if spill is not None:
        kwargs["spill"] = spill
    if workspace is not None:
        kwargs["workspace"] = workspace
    return classes["OperatorConfig"](**kwargs)
