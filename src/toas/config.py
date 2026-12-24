import os
import sys
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import cast

from . import config_assets, config_parsing
from .config_llm import (
    EndpointModelObservation,
    EndpointRateLimitPolicy,
    LLMContinuationPolicy,
    LLMPolicy,
    LLMWirePolicy,
    TargetCatalogEntry,
    TargetGenerationOverrides,
)
from .config_overrides import apply_overrides as _apply_overrides_impl
from .runtime.activity_health import HealthTimingProfile, resolve_health_timing_profile
from .runtime.environment_policy import (
    EnvironmentPolicy,
    EnvironmentProfile,
    RuntimeEnvironmentBinding,
)


@dataclass(frozen=True)
class ExtractionPolicy:
    yaml_position: str = "tail"
    loose_command_fallback: bool = True
    user_shell: bool = True
    operator_command: bool = True
    shell_staging: str = "auto"
    projection_shape: str = "auto"
    native_call_view: str = "json"


@dataclass(frozen=True)
class GenerationPolicy:
    thinking_mode: str = "disabled"
    thinking_budget_tokens: int = 0
    max_tokens: int = 0
    avoid_terms: tuple[str, ...] = ("tool", "tool-call", "function", "function-call")
    max_retries: int = 0
    retry_delay_s: float = 1.0
    transport_mode: str = "chat_messages"
    id_slot: int | None = None
    cache_prompt: bool | None = None
    effort: str = "unset"


@dataclass(frozen=True)
class EndpointCatalogEntry:
    id: str
    base_url: str
    default_model: str = ""
    models: tuple[str, ...] = ()
    api_key_source: str = "env"
    api_key_ref: str = "TOAS_LLM_API_KEY"
    provider: str = ""
    generation: TargetGenerationOverrides = field(default_factory=TargetGenerationOverrides)
    rate_limit: EndpointRateLimitPolicy = field(default_factory=EndpointRateLimitPolicy)
    tags: tuple[str, ...] = ()
    notes: str = ""
    models_last_refreshed_at: str = ""
    model_observations: tuple[EndpointModelObservation, ...] = ()


@dataclass(frozen=True)
class RuntimePolicy:
    context_budget_mode: str = "balanced"
    streaming_mode: str = "enabled"
    command_error_recovery: str = "offline"
    async_runs: str = "enabled"
    async_backend_mode: str = "local"
    cancellation_mode: str = "enabled"
    thinking_stream_mode: str = "disabled"
    prompt_progress_mode: str = "disabled"
    python_runtime: tuple[str, ...] = ()
    powershell_runtime: tuple[str, ...] = ()
    shell_runtime: tuple[str, ...] = ()
    policy_module: str = ".toas/policy.py"


@dataclass(frozen=True)
class HealthTimingPolicy:
    profile: str = "default"
    idle_warning_ms: int | None = None
    first_frame_timeout_ms: int | None = None
    inter_frame_timeout_ms: int | None = None
    host_request_deadline_ms: int | None = None
    recovery_timeout_ms: int | None = None

    def resolve(self) -> HealthTimingProfile:
        overrides = {
            key: value
            for key, value in {
                "idle_warning_ms": self.idle_warning_ms,
                "first_frame_timeout_ms": self.first_frame_timeout_ms,
                "inter_frame_timeout_ms": self.inter_frame_timeout_ms,
                "host_request_deadline_ms": self.host_request_deadline_ms,
                "recovery_timeout_ms": self.recovery_timeout_ms,
            }.items()
            if value is not None
        }
        return resolve_health_timing_profile(self.profile, **overrides)


@dataclass(frozen=True)
class StoragePolicy:
    """Physical event-journal lifecycle settings; zero disables auto-rollover."""

    hot_journal_limit_mb: int = 4
    reasoning_retention: str = "full"


@dataclass(frozen=True)
class ShellPolicy:
    assistant_timeout_s: int = 5
    user_sections: str = "auto"
    assistant_sections: str = "auto"
    show_silent: bool = False
    allowed_commands: tuple[str, ...] = (
        "[",
        "[[",
        "awk",
        "basename",
        "cat",
        "command",
        "cut",
        "date",
        "diff",
        "dirname",
        "echo",
        "false",
        "file",
        "find",
        "grep",
        "head",
        "id",
        "ls",
        "printenv",
        "printf",
        "pwd",
        "readlink",
        "realpath",
        "rg",
        "sed",
        "set",
        "sort",
        "stat",
        "tail",
        "test",
        "tr",
        "tree",
        "true",
        "type",
        "uname",
        "uniq",
        "wc",
        "which",
        "whoami",
    )
    environment: EnvironmentPolicy = field(default_factory=EnvironmentPolicy)

    def __post_init__(self) -> None:
        for name in ("user_sections", "assistant_sections"):
            if not isinstance(value := getattr(self, name), str) or value not in {
                "auto",
                "off",
                "xtrace",
            }:
                raise ValueError(f"shell.{name}: expected auto|off|xtrace, got {value!r}")
        if not isinstance(self.show_silent, bool):
            raise ValueError(f"shell.show_silent: expected bool, got {self.show_silent!r}")


@dataclass(frozen=True)
class CapabilityAdvertisementPolicy:
    profile: str = "core"
    hidden_tools: tuple[str, ...] = ()
    skill_allowlist: tuple[str, ...] | None = None
    skill_denylist: tuple[str, ...] = ()
    native_echo: bool = False
    native_tools: tuple[str, ...] | None = None
    lane: str | None = None


DEFAULT_CAPABILITY_ADVERTISEMENT = CapabilityAdvertisementPolicy()


@dataclass(frozen=True)
class PromptPolicy:
    mode: str = "direct"
    constraints: tuple[str, ...] = ()
    ingress: str = "text-callable"
    output_profile: str = "intention-tail"
    settled_claims: str = "operator"

    def __post_init__(self) -> None:
        if self.settled_claims not in config_parsing.SETTLED_CLAIMS_MODES:
            raise ValueError(
                f"prompt.settled_claims: expected {'|'.join(config_parsing.SETTLED_CLAIMS_MODES)}, got {self.settled_claims!r}"
            )


DEFAULT_RESTORATION_COMPACTORS: dict[str, str] = {"py": 'rg -n -A3 "def |class |import" {file}'}


@dataclass(frozen=True)
class SessionPolicy:
    transcript_path: str = ".toas/session.md"
    bootstrap_prompt_ref: str = "session-start/templates/pragmatic-default_v2"
    continuation_name_format: str = "datetime-slug"
    telemetry_decorations: str = "off"
    model_turn_ids: str = "off"
    telemetry_token_estimator: str = "adaptive"
    turn_namespace_mode: str = "shared_dense"
    turn_user_namespace: str = "numeric"
    turn_assistant_namespace: str = "nato"
    restoration_compaction: bool = True
    restoration_compactors: dict[str, str] = field(
        default_factory=lambda: dict(DEFAULT_RESTORATION_COMPACTORS)
    )


@dataclass(frozen=True)
class ToolWritePolicy:
    newline_style: str = "auto"
    patch_atomic: bool = True


@dataclass(frozen=True)
class BackendStartupPolicy:
    thinking_budget_tokens: int = 0


@dataclass(frozen=True)
class BackendManagedLocalPolicy:
    command: tuple[str, ...] = ()
    cwd: str = ""
    env: tuple[tuple[str, str], ...] = ()
    health_url: str = ""
    health_timeout_s: float = 15.0


@dataclass(frozen=True)
class BackendPolicy:
    mode: str = "external"
    managed_local: BackendManagedLocalPolicy = field(default_factory=BackendManagedLocalPolicy)


@dataclass(frozen=True)
class DiagnosticsPolicy:
    log_level: str = "WARNING"
    log_file: str | None = None


@dataclass(frozen=True)
class SpillProfile:
    """Named spill settings; a None field falls through to the base SpillPolicy."""

    mode: str | None = None
    head_lines: int | None = None
    tail_lines: int | None = None
    elide_duplicates: bool | None = None
    threshold_lines: int | None = None
    threshold_bytes: int | None = None
    preview_lines: int | None = None
    max_line_width: int | None = None
    max_preview_bytes: int | None = None


DEFAULT_SPILL_PROFILES: dict[str, SpillProfile] = {
    "bounded": SpillProfile(threshold_lines=500, threshold_bytes=50_000),
    "test": SpillProfile(
        mode="error_focus",
        head_lines=10,
        tail_lines=20,
        elide_duplicates=True,
        threshold_lines=40,
        threshold_bytes=4000,
        preview_lines=30,
        max_line_width=400,
        max_preview_bytes=4000,
    ),
    "raw": SpillProfile(
        mode="head",
        head_lines=30,
        tail_lines=0,
        elide_duplicates=False,
        threshold_lines=40,
        threshold_bytes=4000,
        preview_lines=30,
        max_line_width=1000,
        max_preview_bytes=8000,
    ),
    "wide": SpillProfile(
        mode="head_tail",
        head_lines=25,
        tail_lines=25,
        elide_duplicates=True,
        threshold_lines=100,
        threshold_bytes=10000,
        preview_lines=50,
        max_line_width=800,
        max_preview_bytes=10000,
    ),
    "diagnostic": SpillProfile(
        mode="head_tail",
        head_lines=40,
        tail_lines=40,
        elide_duplicates=False,
        threshold_lines=250,
        threshold_bytes=25000,
        preview_lines=80,
        max_line_width=1000,
        max_preview_bytes=12000,
    ),
}


@dataclass(frozen=True)
class SpillPolicy:
    default_mode: str = "head_tail"
    head_lines: int = 10
    tail_lines: int = 30
    elide_duplicates: bool = True
    threshold_lines: int = 80
    threshold_bytes: int = 4000
    preview_lines: int = 40
    max_line_width: int = 0
    max_preview_bytes: int = 4000
    safety_brake_lines: int = 1000
    safety_brake_bytes: int = 100_000
    profiles: dict[str, SpillProfile] = field(default_factory=lambda: dict(DEFAULT_SPILL_PROFILES))

    def __post_init__(self) -> None:
        for name in ("safety_brake_lines", "safety_brake_bytes"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"spill.{name} must be a positive integer, got {value!r}")

    def resolve_profile(self, name: str) -> SpillProfile:
        """Return the named profile with every unset field filled from the base policy."""
        profile = self.profiles.get(name, SpillProfile())
        base = SpillProfile(
            mode=self.default_mode,
            head_lines=self.head_lines,
            tail_lines=self.tail_lines,
            elide_duplicates=self.elide_duplicates,
            threshold_lines=self.threshold_lines,
            threshold_bytes=self.threshold_bytes,
            preview_lines=self.preview_lines,
            max_line_width=self.max_line_width,
            max_preview_bytes=self.max_preview_bytes,
        )
        return replace(base, **{k: v for k, v in vars(profile).items() if v is not None})


DEFAULT_READABLE_PATHS: tuple[str, ...] = (
    "~/.agents/skills",
    "~/.gemini/antigravity/skills",
    "~/.gemini/antigravity/builtin/skills",
    "~/.config/toas/skills",
)


@dataclass(frozen=True)
class WorkspacePolicy:
    readable_paths: tuple[str, ...] = DEFAULT_READABLE_PATHS


@dataclass(frozen=True)
class OperatorConfig:
    extraction: ExtractionPolicy = field(default_factory=ExtractionPolicy)
    generation: GenerationPolicy = field(default_factory=GenerationPolicy)
    llm: LLMPolicy = field(default_factory=LLMPolicy)
    runtime: RuntimePolicy = field(default_factory=RuntimePolicy)
    health_timing: HealthTimingPolicy = field(default_factory=HealthTimingPolicy)
    storage: StoragePolicy = field(default_factory=StoragePolicy)
    shell: ShellPolicy = field(default_factory=ShellPolicy)
    capability_advertisement: CapabilityAdvertisementPolicy = field(
        default_factory=CapabilityAdvertisementPolicy
    )
    prompt: PromptPolicy = field(default_factory=PromptPolicy)
    session: SessionPolicy = field(default_factory=SessionPolicy)
    tool_writes: ToolWritePolicy = field(default_factory=ToolWritePolicy)
    backend_startup: BackendStartupPolicy = field(default_factory=BackendStartupPolicy)
    backend: BackendPolicy = field(default_factory=BackendPolicy)
    diagnostics: DiagnosticsPolicy = field(default_factory=DiagnosticsPolicy)
    spill: SpillPolicy = field(default_factory=SpillPolicy)
    workspace: WorkspacePolicy = field(default_factory=WorkspacePolicy)


# ---------------------------------------------------------------------------
# Flatten / unflatten
# ---------------------------------------------------------------------------


def flatten_config(config: OperatorConfig) -> dict[str, object]:
    """Return a flat dict of dotted-key -> value for display."""
    result: dict[str, object] = {}
    for section, values in asdict(config).items():
        if isinstance(values, dict):
            for key, value in values.items():
                result[f"{section}.{key}"] = value
        else:
            result[section] = values
    result.update(
        {
            "llm.wire.effort_mappings": config.llm.effort_mappings,
            "llm.wire.continuation.strategy": config.llm.continuation.strategy,
            "llm.wire.continuation.carriers": config.llm.continuation.carriers,
            "llm.wire.user_agent": config.llm.wire.user_agent,
            "llm.wire.user_agents": config.llm.wire.user_agents,
            "llm.wire.native_lanes": config.llm.wire.native_lanes,
            "llm.wire.reasoning_roundtrip_destinations": tuple(
                asdict(entry) for entry in config.llm.wire.reasoning_roundtrip_destinations
            ),
            **config_assets.flatten_endpoint_fields(config),
            **config_assets.flatten_provider_profile_fields(config),
        }
    )
    return result


def _nested_override(dotted_key: str, value: object) -> dict:
    for part in reversed(config_parsing.config_key_parts(dotted_key)):
        value = {part: value}
    return cast(dict, value)


_VALID_KEYS: frozenset[str] = config_parsing.build_valid_config_keys(OperatorConfig) | {
    "shell.allowed",
    "llm.wire.effort_mappings",
    "llm.wire.continuation.strategy",
    "llm.wire.continuation.carriers",
    "llm.wire.user_agent",
    "llm.wire.user_agents",
    "llm.wire.native_lanes",
    "llm.wire.reasoning_roundtrip_destinations",
}


def valid_config_keys() -> list[str]:
    return sorted(_VALID_KEYS)


def parse_config_value(dotted_key: str, raw: str) -> object:
    return config_parsing.parse_config_value(
        dotted_key, raw, valid_keys=_VALID_KEYS, operator_config_cls=OperatorConfig
    )


def config_value_choices(dotted_key: str) -> tuple[str, ...] | None:
    return config_parsing.config_value_choices(
        dotted_key, valid_keys=_VALID_KEYS, operator_config_cls=OperatorConfig
    )


def apply_overrides(config: OperatorConfig, nested: dict) -> "OperatorConfig":
    return cast(
        OperatorConfig,
        _apply_overrides_impl(
            config,
            nested,
            classes={
                "OperatorConfig": OperatorConfig,
                "ExtractionPolicy": ExtractionPolicy,
                "GenerationPolicy": GenerationPolicy,
                "TargetGenerationOverrides": TargetGenerationOverrides,
                "TargetCatalogEntry": TargetCatalogEntry,
                "EndpointCatalogEntry": EndpointCatalogEntry,
                "EndpointRateLimitPolicy": EndpointRateLimitPolicy,
                "EndpointModelObservation": EndpointModelObservation,
                "LLMPolicy": LLMPolicy,
                "LLMWirePolicy": LLMWirePolicy,
                "LLMContinuationPolicy": LLMContinuationPolicy,
                "RuntimePolicy": RuntimePolicy,
                "HealthTimingPolicy": HealthTimingPolicy,
                "StoragePolicy": StoragePolicy,
                "ShellPolicy": ShellPolicy,
                "EnvironmentPolicy": EnvironmentPolicy,
                "EnvironmentProfile": EnvironmentProfile,
                "RuntimeEnvironmentBinding": RuntimeEnvironmentBinding,
                "CapabilityAdvertisementPolicy": CapabilityAdvertisementPolicy,
                "PromptPolicy": PromptPolicy,
                "SessionPolicy": SessionPolicy,
                "ToolWritePolicy": ToolWritePolicy,
                "BackendStartupPolicy": BackendStartupPolicy,
                "BackendManagedLocalPolicy": BackendManagedLocalPolicy,
                "BackendPolicy": BackendPolicy,
                "DiagnosticsPolicy": DiagnosticsPolicy,
                "SpillPolicy": SpillPolicy,
                "SpillProfile": SpillProfile,
                "WorkspacePolicy": WorkspacePolicy,
            },
        ),
    )


def apply_dotted_override(
    config: OperatorConfig, dotted_key: str, raw_value: str
) -> "OperatorConfig":
    """Parse a dotted-key string value and merge onto config."""
    value = parse_config_value(dotted_key, raw_value)
    nested = _nested_override(dotted_key, value)
    return apply_overrides(config, nested)


# ---------------------------------------------------------------------------
# File loading (toas.toml)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConfigDiagnostic:
    path: Path
    message: str
    line: int | None = None
    column: int | None = None
    exception: Exception | None = None

    def signature(self) -> str:
        loc = f":{self.line}" if self.line is not None else ""
        return f"{self.path.as_posix()}{loc}:{self.message}"

    def summary(self) -> str:
        loc = f" (line {self.line}, col {self.column})" if self.line is not None else ""
        return f"{self.path.as_posix()}{loc}: {self.message}"


def load_file_config_with_diagnostics(path: Path) -> tuple[dict, tuple[ConfigDiagnostic, ...]]:
    """Load config file and return its contents as a nested dict along with any diagnostics."""
    if not path.exists():
        return {}, ()
    if sys.version_info < (3, 11):
        return {}, ()
    import re

    import tomllib  # available in 3.11+

    try:
        with open(path, "rb") as f:
            return tomllib.load(f), ()
    except Exception as exc:
        msg = str(exc)
        m = re.search(r"\(at line (\d+), column (\d+)\)", msg)
        line = int(m.group(1)) if m else None
        col = int(m.group(2)) if m else None
        diag = ConfigDiagnostic(
            path=path.resolve(), message=msg, line=line, column=col, exception=exc
        )
        return {}, (diag,)


def load_file_config(path: Path) -> dict:
    """Load toas.toml and return its contents as a nested dict. Returns {} on any failure."""
    return load_file_config_with_diagnostics(path)[0]


def config_from_file_with_diagnostics(
    path: Path,
) -> tuple[OperatorConfig, tuple[ConfigDiagnostic, ...]]:
    nested, diags = load_file_config_with_diagnostics(path)
    if not nested:
        return OperatorConfig(), diags
    return apply_overrides(OperatorConfig(), nested), diags


def config_from_file(path: Path) -> OperatorConfig:
    return config_from_file_with_diagnostics(path)[0]


def system_config_path() -> Path:
    if configured := os.environ.get("TOAS_SYSTEM_CONFIG"):
        return Path(configured).expanduser().resolve()
    root = (
        Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        if sys.platform == "win32"
        else Path("/etc")
    )
    return root / "toas" / "config.toml"


def override_config_path() -> Path | None:
    configured = os.environ.get("TOAS_CONFIG_OVERRIDE", "").strip()
    return Path(configured).expanduser().resolve() if configured else None


def discover_config_paths(*, workdir: Path, home: Path | None = None) -> tuple[Path, ...]:
    wd, home_dir, override = (
        workdir.resolve(),
        (home or Path.home()).expanduser().resolve(),
        override_config_path(),
    )
    paths = (
        system_config_path(),
        home_dir / ".config" / "toas" / "config.toml",
        home_dir / ".toas.toml",
        wd / ".toas" / "config.toml",
        wd / "toas.toml",
    )
    return (*paths, override) if override is not None else paths


def config_from_discovered_paths_with_diagnostics(
    *, workdir: Path, home: Path | None = None
) -> tuple[OperatorConfig, tuple[ConfigDiagnostic, ...]]:
    config = apply_overrides(OperatorConfig(), config_assets.load_default_config_nested())
    diagnostics: list[ConfigDiagnostic] = []
    for path in discover_config_paths(workdir=workdir, home=home):
        nested, diags = load_file_config_with_diagnostics(path)
        diagnostics.extend(diags)
        if nested:
            config = apply_overrides(config, nested)
    return config, tuple(diagnostics)


def config_from_discovered_paths(*, workdir: Path, home: Path | None = None) -> OperatorConfig:
    return config_from_discovered_paths_with_diagnostics(workdir=workdir, home=home)[0]
