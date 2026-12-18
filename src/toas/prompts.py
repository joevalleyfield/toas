import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypedDict, cast

import yaml

from .assets.loader import list_packaged_assets, load_packaged_asset
from .backend_policy import BackendGenerationPolicy
from .capability_prompts import (
    render_capability_overview,
    render_capability_repo_work,
    render_capability_start_here,
    render_python_toolset_definitions,
    render_tool_definitions,
    visible_tool_names,
)
from .config import DEFAULT_CAPABILITY_ADVERTISEMENT, CapabilityAdvertisementPolicy
from .tools_guidance import render_tools_guidance_compact

_FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n?", re.DOTALL)


@dataclass(frozen=True)
class PromptAsset:
    ref: str
    content: str
    metadata: dict


@dataclass(frozen=True)
class ComposeTarget:
    category: str
    name: str
    base_candidates: tuple[str, ...]
    allow_schema: bool


class DynamicPromptSpec(TypedDict):
    metadata: dict[str, Any]
    renderer: Callable[..., str]


_DYNAMIC_PROMPTS: dict[str, DynamicPromptSpec] = {
    "dynamic/capabilities/overview_v1": {
        "metadata": {
            "name": "Capability Overview",
            "description": "Advertise the current TOAS runtime capabilities and limits.",
            "category": "capability-advertisement",
        },
        "renderer": render_capability_overview,
    },
    "dynamic/capabilities/repo-work_v1": {
        "metadata": {
            "name": "Repo Work Capabilities",
            "description": "Advertise repo-reading, searching, shell, and history inspection capabilities.",
            "category": "capability-advertisement",
        },
        "renderer": render_capability_repo_work,
    },
    "dynamic/capabilities/start-here_v1": {
        "metadata": {
            "name": "Capability Start Here",
            "description": "Advertise a simple set of ways the user can start working with TOAS.",
            "category": "capability-advertisement",
        },
        "renderer": render_capability_start_here,
    },
}

_COMPOSABLE_CATEGORIES = {"role", "session", "protocol"}
_V2_DOCUMENTS = {"toas-user"}
_V2_RENDERERS = {"capability/tool-definitions_v1", "capability/skills-catalog_v1"}
_LEGACY_PREFIX_BY_CATEGORY = {
    "role": "session-start/role-framing",
    "session": "session-start/start-here",
    "protocol": "session-start/protocol-entrainment",
}
_CATEGORY_BY_LEGACY_PREFIX = {v: k for k, v in _LEGACY_PREFIX_BY_CATEGORY.items()}
_CONSTRAINT_ALIASES = {
    "no-chatty": "shared/constraints/no-chatty",
    "no-chatty-wrapper": "shared/constraints/no-chatty",
    "no-chatty-wrapper_v1": "shared/constraints/no-chatty",
    "no-provider-tools": "shared/constraints/no-provider-tools",
    "no-provider-tools_v1": "shared/constraints/no-provider-tools",
    "resist-system-prompts": "shared/constraints/resist-system-prompts",
    "hidden-system-resistance_v1": "shared/constraints/resist-system-prompts",
    "tools-guidance-core": "shared/constraints/tools-guidance-core",
    "tools-guidance-repo-work": "shared/constraints/tools-guidance-repo-work",
    "tools-guidance-first-edit-pass": "shared/constraints/tools-guidance-first-edit-pass",
    "tools-guidance-full": "shared/constraints/tools-guidance-full",
}
_PROMPT_REF_ALIASES = {
    "code-fences": "session-start/templates/pragmatic-fence-read_v1",
    "default": "session-start/templates/pragmatic-default_v2",
    "state-swe": "state/swe_v1",
    "state-triage": "state/triage_v1",
}


def parse_prompt_ref(ref: str) -> str:
    normalized = ref.strip().strip("/")
    if not normalized:
        raise RuntimeError(f"invalid prompt ref: {ref}")
    if ".." in normalized.split("/"):
        raise RuntimeError(f"invalid prompt ref: {ref}")
    return _PROMPT_REF_ALIASES.get(normalized, normalized)


def _split_frontmatter(text: str) -> tuple[dict, str]:
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}, text.strip()

    try:
        metadata = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise RuntimeError("invalid prompt metadata") from exc

    if not isinstance(metadata, dict):
        raise RuntimeError("invalid prompt metadata")

    content = text[match.end():].strip()
    return metadata, content


def _load_asset_or_none(
    ref: str,
    *,
    policy: BackendGenerationPolicy | None = None,
    capability_profile: str = "core",
    capability_hidden_tools: tuple[str, ...] = (),
    skill_advertisement: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT,
) -> PromptAsset | None:
    normalized = parse_prompt_ref(ref)
    try:
        return load_prompt_asset(
            normalized,
            policy=policy,
            capability_profile=capability_profile,
            capability_hidden_tools=capability_hidden_tools,
            skill_advertisement=skill_advertisement,
        )
    except RuntimeError as exc:
        if f"missing prompt: {normalized}" in str(exc):
            return None
        raise


def _load_static_prompt_content(
    ref: str,
) -> str:
    try:
        raw = load_packaged_asset("prompts", ref, suffix=".txt").content
    except RuntimeError as exc:
        raise RuntimeError(f"missing prompt: {ref}") from exc
    _metadata, content = _split_frontmatter(raw)
    return content


def _validate_mode(mode: str) -> str:
    normalized = mode.strip().lower()
    if normalized not in {"direct", "mimic"}:
        raise RuntimeError(f"invalid prompt mode: {mode}")
    return normalized


def _is_dynamic_ref(ref: str) -> bool:
    return ref in _DYNAMIC_PROMPTS


def _resolve_compose_target(ref: str) -> ComposeTarget | None:
    normalized = parse_prompt_ref(ref)
    parts = normalized.split("/")

    if len(parts) >= 2 and parts[0] in _COMPOSABLE_CATEGORIES:
        category = parts[0]
        name = "/".join(parts[1:])
        legacy_prefix = _LEGACY_PREFIX_BY_CATEGORY[category]
        candidates = [f"direct/{category}/{name}", f"{legacy_prefix}/{name}", normalized]
        if category == "protocol":
            candidates.insert(1, f"protocol/{name}")
        return ComposeTarget(category=category, name=name, base_candidates=tuple(dict.fromkeys(candidates)), allow_schema=True)

    if len(parts) >= 3 and parts[0] in {"direct", "mimic"} and parts[1] in _COMPOSABLE_CATEGORIES:
        category = parts[1]
        name = "/".join(parts[2:])
        legacy_prefix = _LEGACY_PREFIX_BY_CATEGORY[category]
        candidates = [f"direct/{category}/{name}", f"{legacy_prefix}/{name}"]
        if category == "protocol":
            candidates.insert(1, f"protocol/{name}")
        if parts[0] == "direct":
            candidates.insert(0, normalized)
        return ComposeTarget(category=category, name=name, base_candidates=tuple(dict.fromkeys(candidates)), allow_schema=True)

    for legacy_prefix, category in _CATEGORY_BY_LEGACY_PREFIX.items():
        needle = f"{legacy_prefix}/"
        if normalized.startswith(needle):
            name = normalized[len(needle):]
            candidates = [f"direct/{category}/{name}", normalized]
            if category == "protocol":
                candidates.insert(1, f"protocol/{name}")
            return ComposeTarget(
                category=category,
                name=name,
                base_candidates=tuple(dict.fromkeys(candidates)),
                allow_schema=True,
            )
    return None


def _resolve_constraint_ref(constraint: str) -> str:
    normalized = parse_prompt_ref(constraint)
    if normalized.startswith("shared/constraints/"):
        return normalized
    return _CONSTRAINT_ALIASES.get(normalized, f"shared/constraints/{normalized}")


def _load_required_layer(
    candidates: tuple[str, ...],
    *,
    policy: BackendGenerationPolicy | None = None,
    capability_profile: str = "core",
    capability_hidden_tools: tuple[str, ...] = (),
    skill_advertisement: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT,
) -> str:
    for ref in candidates:
        asset = _load_asset_or_none(
            ref,
            policy=policy,
            capability_profile=capability_profile,
            capability_hidden_tools=capability_hidden_tools,
            skill_advertisement=skill_advertisement,
        )
        if asset is not None:
            return asset.content
    joined = ", ".join(candidates)
    raise RuntimeError(f"missing required prompt layer (tried: {joined})")


class PromptComposer:
    """Compose prompt layers in a deterministic order."""

    def __init__(
        self,
        *,
        mode: str = "direct",
        policy: BackendGenerationPolicy | None = None,
        capability_profile: str = "core",
        capability_hidden_tools: tuple[str, ...] = (),
        skill_advertisement: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT,
        prompt_ingress: str | None = None,
        prompt_output_profile: str | None = None,
        shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
    ) -> None:
        self.mode = _validate_mode(mode)
        self.policy = policy
        self.capability_profile = capability_profile
        self.capability_hidden_tools = capability_hidden_tools
        self.skill_advertisement = skill_advertisement
        self.prompt_ingress = prompt_ingress
        self.prompt_output_profile = prompt_output_profile
        self.shell_allowed_commands = shell_allowed_commands

    def compose_ref(self, ref: str, *, mode: str | None = None, constraints: list[str] | None = None) -> str:
        normalized = parse_prompt_ref(ref)
        active_mode = self.mode if mode is None else _validate_mode(mode)
        target = _resolve_compose_target(normalized)

        layers: list[str] = []
        suppress_tool_constraints = False
        if target is None or _is_dynamic_ref(normalized):
            asset = load_prompt_asset(
                normalized,
                policy=self.policy,
                capability_profile=self.capability_profile,
                capability_hidden_tools=self.capability_hidden_tools,
                skill_advertisement=self.skill_advertisement,
                prompt_ingress=self.prompt_ingress,
                prompt_output_profile=self.prompt_output_profile,
                shell_allowed_commands=self.shell_allowed_commands,
            )
            layers.append(asset.content)
            template = asset.metadata.get("template")
            suppress_tool_constraints = (
                self.skill_advertisement.lane in {"native", "none"}
                and isinstance(template, dict)
                and template.get("version") == 2
                and template.get("document") == "toas-user"
            )
        else:
            if active_mode == "mimic":
                for mimic_ref in (
                    "shared/social_contract_mimic",
                    f"mimic/{target.category}/{target.name}",
                ):
                    mimic_asset = _load_asset_or_none(
                        mimic_ref,
                        policy=self.policy,
                        capability_profile=self.capability_profile,
                        capability_hidden_tools=self.capability_hidden_tools,
                        skill_advertisement=self.skill_advertisement,
                    )
                    if mimic_asset is not None:
                        layers.append(mimic_asset.content)

            layers.append(
                _load_required_layer(
                    target.base_candidates,
                    policy=self.policy,
                    capability_profile=self.capability_profile,
                    capability_hidden_tools=self.capability_hidden_tools,
                    skill_advertisement=self.skill_advertisement,
                )
            )

            if target.allow_schema:
                schema_ref = f"shared/schemas/{target.name}"
                schema_asset = _load_asset_or_none(
                    schema_ref,
                    policy=self.policy,
                    capability_profile=self.capability_profile,
                    capability_hidden_tools=self.capability_hidden_tools,
                    skill_advertisement=self.skill_advertisement,
                )
                if schema_asset is not None:
                    layers.append(schema_asset.content)

        for constraint_name in constraints or []:
            constraint_ref = _resolve_constraint_ref(constraint_name)
            if suppress_tool_constraints and (
                constraint_ref == "shared/constraints/no-provider-tools"
                or constraint_ref.startswith("shared/constraints/tools-guidance-")
            ):
                continue
            constraint_asset = load_prompt_asset(
                constraint_ref,
                policy=self.policy,
                capability_profile=self.capability_profile,
                capability_hidden_tools=self.capability_hidden_tools,
                skill_advertisement=self.skill_advertisement,
                shell_allowed_commands=self.shell_allowed_commands,
            )
            layers.append(constraint_asset.content)

        return "\n\n".join(part for part in layers if part).strip()

    def compose_template(
        self,
        refs: list[str],
        *,
        mode: str | None = None,
        constraints: list[str] | None = None,
    ) -> str:
        active_mode = self.mode if mode is None else _validate_mode(mode)
        if not refs:
            raise RuntimeError("invalid template spec: refs must be a non-empty list")

        targets: list[ComposeTarget] = []
        for ref in refs:
            if not isinstance(ref, str) or not ref.strip():
                raise RuntimeError("invalid template spec: refs must be non-empty strings")
            target = _resolve_compose_target(ref)
            if target is None:
                raise RuntimeError(f"invalid template ref: {ref}")
            targets.append(target)

        layers: list[str] = []
        if active_mode == "mimic":
            social = _load_asset_or_none(
                "shared/social_contract_mimic",
                policy=self.policy,
                capability_profile=self.capability_profile,
                capability_hidden_tools=self.capability_hidden_tools,
                skill_advertisement=self.skill_advertisement,
            )
            if social is not None:
                layers.append(social.content)

        for target in targets:
            if active_mode == "mimic":
                mimic_ref = f"mimic/{target.category}/{target.name}"
                mimic_asset = _load_asset_or_none(
                    mimic_ref,
                    policy=self.policy,
                    capability_profile=self.capability_profile,
                    capability_hidden_tools=self.capability_hidden_tools,
                    skill_advertisement=self.skill_advertisement,
                )
                if mimic_asset is not None:
                    layers.append(mimic_asset.content)
            layers.append(
                _load_required_layer(
                    target.base_candidates,
                    policy=self.policy,
                    capability_profile=self.capability_profile,
                    capability_hidden_tools=self.capability_hidden_tools,
                    skill_advertisement=self.skill_advertisement,
                )
            )
            if target.allow_schema:
                schema_ref = f"shared/schemas/{target.name}"
                schema_asset = _load_asset_or_none(
                    schema_ref,
                    policy=self.policy,
                    capability_profile=self.capability_profile,
                    capability_hidden_tools=self.capability_hidden_tools,
                    skill_advertisement=self.skill_advertisement,
                )
                if schema_asset is not None:
                    layers.append(schema_asset.content)

        for constraint_name in constraints or []:
            constraint_ref = _resolve_constraint_ref(constraint_name)
            constraint_asset = load_prompt_asset(
                constraint_ref,
                policy=self.policy,
                capability_profile=self.capability_profile,
                capability_hidden_tools=self.capability_hidden_tools,
                skill_advertisement=self.skill_advertisement,
                shell_allowed_commands=self.shell_allowed_commands,
            )
            layers.append(constraint_asset.content)

        return "\n\n".join(part for part in layers if part).strip()


def _render_template_asset(
    metadata: dict,
    *,
    policy: BackendGenerationPolicy | None = None,
    capability_profile: str = "core",
    capability_hidden_tools: tuple[str, ...] = (),
    skill_advertisement: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT,
    prompt_ingress: str | None = None,
    prompt_output_profile: str | None = None,
    shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
) -> str | None:
    template = metadata.get("template")
    if not isinstance(template, dict):
        return None

    if template.get("version", 1) == 2:
        return _render_template_v2(
            template,
            policy=policy,
            capability_profile=capability_profile,
            capability_hidden_tools=capability_hidden_tools,
            skill_advertisement=skill_advertisement,
            prompt_ingress=prompt_ingress,
            prompt_output_profile=prompt_output_profile,
            shell_allowed_commands=shell_allowed_commands,
        )

    refs = template.get("refs")
    if not isinstance(refs, list):
        raise RuntimeError("invalid template spec: refs must be a list")

    mode_raw = template.get("mode", "direct")
    if not isinstance(mode_raw, str):
        raise RuntimeError("invalid template spec: mode must be a string")

    constraints_raw = template.get("constraints", [])
    if constraints_raw is None:
        constraints = []
    elif isinstance(constraints_raw, list) and all(isinstance(item, str) for item in constraints_raw):
        constraints = constraints_raw
    else:
        raise RuntimeError("invalid template spec: constraints must be a list of strings")

    composer = PromptComposer(
        mode=mode_raw,
        policy=policy,
        capability_profile=capability_profile,
        capability_hidden_tools=capability_hidden_tools,
        skill_advertisement=skill_advertisement,
        shell_allowed_commands=shell_allowed_commands,
    )
    return composer.compose_template(refs, constraints=constraints)


def _v2_condition_matches(
    condition: object,
    *,
    ingress: str,
    advertisement_lane: str,
    output_profile: str,
    visible_tools: tuple[str, ...],
) -> bool:
    if condition is None:
        return True
    if not isinstance(condition, dict) or not condition:
        raise RuntimeError("invalid template v2 condition: expected typed conditions")
    for key, expected in condition.items():
        values = expected if isinstance(expected, list) else [expected]
        if not values or not all(isinstance(value, str) and value for value in values):
            raise RuntimeError("invalid template v2 condition: expected non-empty string values")
        if key == "ingress":
            matches = ingress in values
        elif key == "advertisement_lane":
            matches = advertisement_lane in values
        elif key == "output_profile":
            matches = output_profile in values
        elif key == "tool_visible":
            matches = any(value in visible_tools for value in values)
        else:
            raise RuntimeError(f"invalid template v2 condition: {key}")
        if not matches:
            return False
    return True


def _render_v2_dynamic_block(
    renderer: str,
    *,
    options: object,
    capability_profile: str,
    capability_hidden_tools: tuple[str, ...],
    skill_advertisement: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT,
    shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
) -> str:
    if renderer not in _V2_RENDERERS:
        raise RuntimeError(f"invalid template v2 renderer: {renderer}")
    if renderer == "capability/skills-catalog_v1":
        from .skills import render_skills_catalog

        return render_skills_catalog(advertisement=skill_advertisement)
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise RuntimeError("invalid template v2 renderer options: expected a mapping")
    allowed = {"canonical_arguments_key", "format", "profile", "hidden_tools", "exclude_tools", "inert_schema"}
    unknown = set(options) - allowed
    if unknown:
        raise RuntimeError(f"invalid template v2 renderer options: {', '.join(sorted(unknown))}")
    profile = capability_profile if options.get("profile", "effective") == "effective" else options.get("profile")
    hidden = capability_hidden_tools if options.get("hidden_tools", "effective") == "effective" else options.get("hidden_tools")
    if not isinstance(profile, str):
        raise RuntimeError("invalid template v2 renderer profile")
    if not isinstance(hidden, (list, tuple)) or not all(isinstance(name, str) for name in hidden):
        raise RuntimeError("invalid template v2 renderer hidden_tools")
    excluded = options.get("exclude_tools", [])
    if not isinstance(excluded, list) or not all(isinstance(name, str) for name in excluded):
        raise RuntimeError("invalid template v2 renderer exclude_tools")
    inert_schema = options.get("inert_schema", False)
    if not isinstance(inert_schema, bool):
        raise RuntimeError("invalid template v2 renderer inert_schema")
    common = {"profile": profile, "hidden_tools": (*hidden, *excluded), "skill_advertisement": skill_advertisement, "shell_allowed_commands": shell_allowed_commands}
    if options.get("format", "yaml") == "python_toolset":
        return render_python_toolset_definitions(**common)  # type: ignore[arg-type]
    return render_tool_definitions(**common, inert_schema=inert_schema, canonical_arguments_key=str(options.get("canonical_arguments_key", "arguments")))  # type: ignore[arg-type]


def _render_template_v2(
    template: dict,
    *,
    policy: BackendGenerationPolicy | None,
    capability_profile: str,
    capability_hidden_tools: tuple[str, ...],
    skill_advertisement: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT,
    prompt_ingress: str | None,
    prompt_output_profile: str | None,
    shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
) -> str:
    document = template.get("document")
    if document not in _V2_DOCUMENTS:
        raise RuntimeError(f"invalid template v2 document: {document}")
    defaults = template.get("defaults", {})
    if not isinstance(defaults, dict):
        raise RuntimeError("invalid template v2 defaults: expected a mapping")
    ingress = prompt_ingress if prompt_ingress is not None else defaults.get("ingress", "text-callable")
    advertisement_lane = skill_advertisement.lane
    if advertisement_lane is not None:
        ingress = advertisement_lane
    output_profile = (
        prompt_output_profile
        if prompt_output_profile is not None
        else defaults.get("output_profile", "plain")
    )
    if not isinstance(ingress, str) or not isinstance(output_profile, str):
        raise RuntimeError("invalid template v2 defaults")

    blocks = template.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise RuntimeError("invalid template v2 blocks: expected a non-empty list")
    visible = visible_tool_names(profile=capability_profile, hidden_tools=capability_hidden_tools)
    rendered: list[str] = []
    seen_ids: set[str] = set()
    for block in blocks:
        if not isinstance(block, dict):
            raise RuntimeError("invalid template v2 block: expected a mapping")
        block_id = block.get("id")
        if not isinstance(block_id, str) or not block_id or block_id in seen_ids:
            raise RuntimeError("invalid template v2 block id")
        seen_ids.add(block_id)
        if not _v2_condition_matches(
            block.get("when"),
            ingress=ingress,
            advertisement_lane=advertisement_lane or "legacy",
            output_profile=output_profile,
            visible_tools=visible,
        ):
            continue
        asset_ref = block.get("asset")
        renderer = block.get("renderer")
        if (isinstance(asset_ref, str)) == (isinstance(renderer, str)):
            raise RuntimeError(f"invalid template v2 block source: {block_id}")
        if isinstance(asset_ref, str):
            content = load_prompt_asset(
                asset_ref,
                policy=policy,
                capability_profile=capability_profile,
                capability_hidden_tools=capability_hidden_tools,
                skill_advertisement=skill_advertisement,
            ).content
        else:
            content = _render_v2_dynamic_block(
                cast(str, renderer),
                options=block.get("options"),
                capability_profile=capability_profile,
                capability_hidden_tools=capability_hidden_tools,
                skill_advertisement=skill_advertisement,
                shell_allowed_commands=shell_allowed_commands,
            )
        if block.get("separator_before"):
            content = f"---\n\n{content}"
        rendered.append(content)

    return "\n\n".join(rendered).strip()


def load_prompt_asset(
    ref: str,
    *,
    policy: BackendGenerationPolicy | None = None,
    capability_profile: str = "core",
    capability_hidden_tools: tuple[str, ...] = (),
    skill_advertisement: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT,
    prompt_ingress: str | None = None,
    prompt_output_profile: str | None = None,
    shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
) -> PromptAsset:
    normalized = parse_prompt_ref(ref)
    if normalized in _DYNAMIC_PROMPTS:
        dynamic: DynamicPromptSpec = _DYNAMIC_PROMPTS[normalized]
        renderer = dynamic["renderer"]
        if normalized == "dynamic/capabilities/overview_v1":
            content = renderer(policy=policy, profile=capability_profile, hidden_tools=capability_hidden_tools)
        elif normalized == "dynamic/capabilities/repo-work_v1":
            content = renderer(profile=capability_profile, hidden_tools=capability_hidden_tools)
        else:
            content = renderer()
        return PromptAsset(
            ref=normalized,
            content=content,
            metadata=dynamic["metadata"],
        )
    if normalized in {
        "shared/constraints/tools-guidance-core",
        "shared/constraints/tools-guidance-repo-work",
        "shared/constraints/tools-guidance-first-edit-pass",
        "shared/constraints/tools-guidance-full",
    }:
        prefix = _load_static_prompt_content(
            normalized,
        )
        return PromptAsset(
            ref=normalized,
            content=f"{prefix}\n\n{render_tools_guidance_compact(shell_allowed_commands=shell_allowed_commands)}",
            metadata={"category": "constraint"},
        )
    if normalized.startswith("state/"):
        template_name = normalized[len("state/") :]
        # Check if there is a static packaged prompt asset first (e.g. instructions)
        try:
            raw = load_packaged_asset("prompts", normalized, suffix=".txt").content
            metadata, content = _split_frontmatter(raw)
            return PromptAsset(ref=normalized, content=content, metadata=metadata)
        except RuntimeError:
            pass

        from .runtime.state_step import load_state_template, render_state_template

        try:
            data = load_state_template(template_name)
        except RuntimeError as exc:
            raise RuntimeError(f"missing prompt: {normalized}") from exc
        content = render_state_template(template_name)
        metadata = {
            "name": data.get("name", template_name),
            "description": data.get("description", ""),
            "category": data.get("category", "state"),
        }
        return PromptAsset(ref=normalized, content=content, metadata=metadata)
    try:
        raw = load_packaged_asset("prompts", normalized, suffix=".txt").content
    except RuntimeError as exc:
        raise RuntimeError(f"missing prompt: {normalized}") from exc

    metadata, content = _split_frontmatter(raw)
    rendered_template = _render_template_asset(
        metadata,
        policy=policy,
        capability_profile=capability_profile,
        capability_hidden_tools=capability_hidden_tools,
        skill_advertisement=skill_advertisement,
        prompt_ingress=prompt_ingress,
        prompt_output_profile=prompt_output_profile,
        shell_allowed_commands=shell_allowed_commands,
    )
    if rendered_template is not None:
        content = rendered_template
    return PromptAsset(ref=normalized, content=content, metadata=metadata)


def load_prompt(
    kind: str,
    version: str,
    *,
    mode: str = "direct",
    constraints: list[str] | None = None,
    policy: BackendGenerationPolicy | None = None,
    capability_profile: str = "core",
    capability_hidden_tools: tuple[str, ...] = (),
    skill_advertisement: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT,
    prompt_ingress: str | None = None,
    prompt_output_profile: str | None = None,
    shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
) -> str:
    return load_prompt_ref(
        f"{kind}/{version}",
        mode=mode,
        constraints=constraints,
        policy=policy,
        capability_profile=capability_profile,
        capability_hidden_tools=capability_hidden_tools,
        skill_advertisement=skill_advertisement,
        prompt_ingress=prompt_ingress,
        prompt_output_profile=prompt_output_profile,
        shell_allowed_commands=shell_allowed_commands,
    )


def load_prompt_ref(
    ref: str,
    *,
    mode: str = "direct",
    constraints: list[str] | None = None,
    policy: BackendGenerationPolicy | None = None,
    capability_profile: str = "core",
    capability_hidden_tools: tuple[str, ...] = (),
    skill_advertisement: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT,
    prompt_ingress: str | None = None,
    prompt_output_profile: str | None = None,
    shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
) -> str:
    composer = PromptComposer(
        mode=mode,
        policy=policy,
        capability_profile=capability_profile,
        capability_hidden_tools=capability_hidden_tools,
        skill_advertisement=skill_advertisement,
        prompt_ingress=prompt_ingress,
        prompt_output_profile=prompt_output_profile,
        shell_allowed_commands=shell_allowed_commands,
    )
    return composer.compose_ref(ref, constraints=constraints)


def prompt_messages(kind: str, messages: list[dict], version: str, *, mode: str = "direct") -> list[dict]:
    return [
        {"role": "system", "content": load_prompt(kind, version=version, mode=mode)},
        *messages,
    ]


def list_prompt_assets(prefix: str | None = None) -> list[PromptAsset]:
    normalized_prefix = None
    if prefix is not None:
        normalized_prefix = parse_prompt_ref(prefix)

    assets = []
    if prefix is None:
        candidate_dynamic = sorted(_DYNAMIC_PROMPTS)
    else:
        candidate_dynamic = sorted(
            ref for ref in _DYNAMIC_PROMPTS if ref == normalized_prefix or ref.startswith(f"{normalized_prefix}/")
        )

    for ref in candidate_dynamic:
        assets.append(load_prompt_asset(ref))

    static_refs = list_packaged_assets("prompts", suffix=".txt")
    if normalized_prefix is not None:
        static_refs = [
            ref
            for ref in static_refs
            if ref == normalized_prefix or ref.startswith(f"{normalized_prefix}/")
        ]
    for ref in static_refs:
        if ref in _DYNAMIC_PROMPTS:
            continue
        assets.append(load_prompt_asset(ref))

    from .runtime.state_step import list_state_templates

    state_refs = [f"state/{name}" for name in list_state_templates()]
    if normalized_prefix is not None:
        state_refs = [
            ref
            for ref in state_refs
            if ref == normalized_prefix or ref.startswith(f"{normalized_prefix}/")
        ]
    for ref in state_refs:
        assets.append(load_prompt_asset(ref))

    if not assets and normalized_prefix is not None:
        raise RuntimeError(f"missing prompt prefix: {normalized_prefix}")
    assets.sort(key=lambda asset: asset.ref)
    return assets
