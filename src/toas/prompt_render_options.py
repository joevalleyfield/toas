"""Explicit prompt rendering options and output attribution language."""

from dataclasses import dataclass

from .backend_policy import BackendGenerationPolicy
from .config import DEFAULT_CAPABILITY_ADVERTISEMENT, CapabilityAdvertisementPolicy, OperatorConfig

_OUTPUT_ATTRIBUTION_BY_SECTIONS: dict[str, str] = {
    "auto": (
        "`streams=combined` merges stderr into stdout (`out=` can save the merged\n"
        "  stream; `err=` requires separate streams, the default). Printing\n"
        "  `::toas:section <label>` creates nested inert blocks with their own spill\n"
        "  bounds and `block_id` (`sections=auto` is the default; `sections=off`\n"
        "  leaves header lines raw). On `bash exec`, `sections=xtrace` traces command\n"
        "  boundaries automatically (implying `streams=combined`, incompatible with\n"
        "  `out=`/`err=`/`streams=separate`, tracking silent `cd` paths, keeping\n"
        "  ordinary commands inline as `$ cmd`, enriching `cat`/`head`/`tail`/`sed -n`\n"
        "  reads as nested `kind=file` blocks, and showing silent commands with `show_silent=true`),"
    ),
    "xtrace": (
        "`bash exec` traces command boundaries automatically by default (merging\n"
        "  stderr into stdout, tracking silent `cd` paths, keeping ordinary commands\n"
        "  inline as `$ cmd`, enriching `cat`/`head`/`tail`/`sed -n` reads as nested\n"
        "  `kind=file` blocks, and showing silent commands with `show_silent=true`).\n"
        "  If you need `out=`/`err=` redirection or separate streams, `sections=auto`\n"
        "  restores separate streams (and turns `::toas:section <label>` lines into\n"
        "  nested inert blocks), `sections=off` leaves output raw,"
    ),
    "off": (
        "`streams=combined` merges stderr into stdout (`out=` can save the merged stream; `err=` requires separate streams, the default).\n"
        "  Section parsing is off by default (`sections=off`). If you want nested inert blocks, `sections=auto` splits on\n"
        "  `::toas:section <label>` lines, and `sections=xtrace` (on `bash exec`) traces command boundaries automatically\n"
        "  (implying `streams=combined`, incompatible with `out=`/`err=`/`streams=separate`, tracking silent `cd` paths, keeping\n"
        "  ordinary commands inline as `$ cmd`, enriching `cat`/`head`/`tail`/`sed -n` reads as\n"
        "  nested `kind=file` blocks, and showing silent commands with `show_silent=true`),"
    ),
}


@dataclass(frozen=True)
class PromptRenderOptions:
    """Explicit runtime options controlling prompt and template rendering."""

    policy: BackendGenerationPolicy | None = None
    capability_profile: str = "core"
    capability_hidden_tools: tuple[str, ...] = ()
    skill_advertisement: CapabilityAdvertisementPolicy = DEFAULT_CAPABILITY_ADVERTISEMENT
    prompt_ingress: str | None = None
    prompt_output_profile: str | None = None
    shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None
    shell_assistant_sections: str = "auto"

    def __post_init__(self) -> None:
        if self.shell_assistant_sections not in _OUTPUT_ATTRIBUTION_BY_SECTIONS:
            raise ValueError(
                f"shell_assistant_sections: expected auto|off|xtrace, got {self.shell_assistant_sections!r}"
            )

    @classmethod
    def from_config(
        cls,
        config: OperatorConfig,
        *,
        policy: BackendGenerationPolicy | None = None,
        shell_allowed_commands: tuple[str, ...] | list[str] | set[str] | None = None,
        working: list[dict] | None = None,
        events: list[dict] | None = None,
    ) -> "PromptRenderOptions":
        """Build render options from effective operator config and shell grants."""
        from .runtime.model_targets import resolve_branch_native_lane

        config, _ = resolve_branch_native_lane(config, working=working or [], events=events or [])
        return cls(
            policy=policy,
            capability_profile=config.capability_advertisement.profile,
            capability_hidden_tools=config.capability_advertisement.hidden_tools,
            skill_advertisement=config.capability_advertisement,
            prompt_ingress=config.prompt.ingress,
            prompt_output_profile=config.prompt.output_profile,
            shell_allowed_commands=shell_allowed_commands,
            shell_assistant_sections=config.shell.assistant_sections,
        )
