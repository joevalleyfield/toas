Filed as: 261216-asset-backed-baseline-config-and-provider-profiles
FKA:
AKA: asset-backed baseline config; provider profiles; default toas.toml asset
Legacy index:

Depends on: `261216-split-llm-policy-into-coherent-sub-policies`
Related: `261126-opencode-go-subscription`; `261216-continuation-id-and-kv-cache-affinity`; `261213-per-endpoint-generation-knob-mapping`

keywords: inception, feature, config, assets, endpoints, providers, compatibility

# Asset-backed baseline config and provider profiles

## Intent

Replace hardcoded Python config-of-last-resort defaults with an inspectable, versioned asset config layer (`src/toas/assets/config/...`) and reusable provider profiles so verified endpoint wire knowledge is preserved as data rather than lost in chat or hand-copied into user `toas.toml` files.

## Context & Motivation

Today `src/toas/assets/` ships `help/`, `presentation/`, `procedures/`, `prompts/`, `skills/`, and `state/`, but zero baseline config or provider-profile assets. Every fallback default is hardcoded in `src/toas/config.py`, and `effort_mappings` / `continuation_carriers` start empty (`{}`). Operators must rediscover and hand-copy provider wire requirements into `~/.config/toas/config.toml`.

## Stashed Verified Provider Wire Knowledge (2026-12-16)

### OpenAI-shaped endpoints (Chat Completions / Responses)
| Provider / Gateway | Continuation / Cache-Affinity Carrier | Constraints & Notes |
| --- | --- | --- |
| **OpenAI & Azure OpenAI** | `body:prompt_cache_key` | Max **64 chars**; hashed with initial prefix (~256–1024 tokens) for KV-cache replica routing. Optional `prompt_cache_retention` (`"in_memory"` / `"24h"`) is a separate TTL knob. |
| **OpenCode Go / Zen** | `header:x-opencode-session` (**mandatory**) | Missing header returns HTTP 400 (`MissingSessionID`). Expects a stable opaque ID per conversation (`ses_<alnum>`). Also expects a descriptive `User-Agent` (separate slice under `261126-opencode-go-subscription`). |
| **OpenRouter** | `header:x-session-id` or `body:session_id` / `body:prompt_cache_key` | Max **256 chars**; pins downstream provider routing (Provider Sticky Routing). |
| **Fireworks AI** | `header:x-session-affinity` or `body:prompt_cache_key` / `body:user` | Pins serverless replicas for automatic prefix caching. |
| **xAI (Grok)** | `header:x-grok-conv-id` or `body:prompt_cache_key` | Sticky routing for automatic prefix caching. |
| **vLLM (`vllm-router`)** | `header:x-session-id` | Consistent-hash worker routing for Automatic Prefix Caching (APC). |
| **SGLang** | `body:session_id` or `header:X-SMG-Routing-Key` | Session RadixAttention (`--enable-session-radix-cache`). |
| **llama.cpp (`llama-server`)** | `generation.id_slot` + `generation.cache_prompt` | Local integer slot + bool (already wired in `src/toas/backend_policy.py`). Verified on local `Qwen 4 A3B Q8_K_XL` (`261213-effort-behavioral-effect-unmeasured`): effort dialect `('xhigh', 'high', 'low', 'off')` mapped via `reasoning_effort` requires `thinking_mode = "enabled"` for non-`off` levels. |

### Gemini-shaped endpoints (`generativelanguage.googleapis.com` / Vertex AI / gateways)
- **Direct Google AI Studio & Vertex AI**: Implicit caching is automatic on Gemini 2.5 / 3 / 4 (strictly prefix-dependent, reported in `usageMetadata.cachedContentTokenCount`, captured by TOAS as `usage.cached_tokens`; ~4,096-token minimum on Gemini 4). **No `prompt_cache_key` body field exists**; direct Gemini REST rejects unknown JSON body fields with HTTP 400 `INVALID_ARGUMENT`.
- **Gemini-shaped proxies / gateways** (Vercel AI Gateway, LiteLLM, custom routers): Read HTTP headers such as `header:x-session-affinity` or `header:x-session-id` for sticky upstream worker routing.

## In Scope (after `261216-split-llm-policy-into-coherent-sub-policies`)

- [x] Define the lowest-precedence asset config layer (`src/toas/assets/config/defaults.toml` and/or `provider_profiles.toml`) loaded beneath `/etc/toas/config.toml`, `~/.config/toas/config.toml`, workspace `.toas/config.toml`, and branch overrides. (Slice 1: `src/toas/assets/config/defaults.toml` + `src/toas/config_assets.py` loaded beneath `discover_config_paths(...)` with 100% `OperatorConfig()` parity. Slice 2: added packaged `src/toas/assets/config/provider_profiles.toml` covering `openai`, `azure-openai`, `opencode-go`, `opencode-zen`, `openrouter`, `fireworks`, `xai`, `vllm`, `sglang`, `llama-cpp`, `gemini-direct`, and `gemini-proxy`.)
- [x] Attribute asset-supplied defaults explicitly in `/config show --sources` (e.g., `asset:defaults.toml`). (Slice 1: `build_config_sources` attributes packaged keys as `asset:defaults.toml`, keeps `None`/empty unset keys as `default`, and updates precedence legends in `operator_command_config_help.py`, `assets/help/config.yaml`, and `docs/capabilities.md`. Slice 2: profile-supplied endpoint and wire fields are attributed as `asset:provider_profiles.toml:<name>` while explicit file/session/policy overrides retain their winning source.)
- [x] Let endpoints opt into a named provider profile (or override individual wire fields) without silently mutating strict or unknown custom endpoints. (Slice 2: endpoints opt in via `profile = "<name>"` on `[[llm.endpoints]]`, recorded in `LLMWirePolicy.endpoint_profiles` to preserve `EndpointCatalogEntry`'s 13-attribute `R0902` ceiling; unprofiled endpoints are untouched, unknown profiles raise `ValueError`, and explicit endpoint/wire overrides win cleanly.)
- [x] Preserve 100% coverage and zero regressions on existing user configs. (Slice 2: verified 100.00% statement coverage across `config_assets.py`, `config_llm.py`, `config_overrides.py`, `config.py`, and `policy_edges.py`, plus `ruff`, `mypy`, `check_metrics.py`, and end-to-end `toas step` `/config show llm --sources` inspection.)
