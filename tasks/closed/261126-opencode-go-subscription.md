Filed as: 261126-opencode-go-subscription
FKA:
AKA: opencode go subscription; go subscription good-citizen; user agent spoofing config; session id strategy
Legacy index:

keywords: transport, config, tooling, inception, research, compatibility, parity

# OpenCode Go subscription capability in TOAS (good-citizen use)

One-line intent: update TOAS so it can use an OpenCode Go subscription as a
good citizen, which also opens a config interface for spoofing user agents
and for choosing session-id strategies — capabilities wanted regardless.

## Current Reality

TOAS has not been updated for OpenCode's Go subscription. The source points
to OpenCode's docs on where a Go subscription can be used and notes that
TOAS needs updates to be a good citizen of that subscription. Independently
of the subscription, the source wants two features in that area: full
spoofing of user agents through a config interface, and several ways of
doing session ids.

## Desired Reality

- TOAS can authenticate and operate against an OpenCode Go subscription
  correctly (a "good citizen": correct auth, headers, rate/usage behavior).
- A config interface exists to set/spoof user agents (full spoofing),
  usable for any transport, not only the Go subscription.
- A config interface for choosing session-id strategies (multiple ways of
  forming/deriving session ids).

## Gap Analysis

- Understand what "good citizen" concretely requires for a Go subscription
  (auth shape, required headers, token handling, any usage constraints).
- A user-agent config surface (today the agent/UA is presumably fixed or
  derived, not operator-configurable).
- A session-id strategy config surface (today likely a single fixed scheme).

## Known Facts / Assumptions / Unknowns

Facts (verified):
- The source explicitly wants UA spoofing and session-id flexibility as
  features in their own right, not only as byproducts of Go support.
- OpenCode Go docs (`opencode.ai/docs/console/go/#where-can-i-use-it`,
  verified via web search 2026-12-17) specify the good-citizen contract for
  coding-agent clients using `https://opencode.ai/inference/go`:
  1. **Product-specific `User-Agent`**: Clients must identify themselves with
     their own product-specific `User-Agent` (e.g. `toas/0.1.0`); generic
     SDK/HTTP-library defaults (e.g. `OpenAI/Python ...`, `axios`, `curl`,
     `bun-fetch`) or blank UAs are restricted/flagged.
  2. **Mandatory session header (`x-opencode-session`)**: Every conversational
     request must include a stable per-conversation session ID in
     `x-opencode-session` (omitting it returns HTTP `400 MissingSessionID`).
     (Already wired via [261216-continuation-id-and-kv-cache-affinity.md](261216-continuation-id-and-kv-cache-affinity.md)
     and `provider_profiles.toml`.)
  3. **Bearer authentication**: Standard `Authorization: Bearer <token>`
     (keys prefixed `oc_sk_...`), already satisfied by `OpenAIDriver` via
     `api_key_source`/`api_key_ref`.
- `EndpointCatalogEntry` is at its Pylint `R0902` ceiling (13 attributes);
  per-endpoint wire settings (`endpoint_profiles`, `continuation.carriers`,
  `user_agents`) live under `LLMWirePolicy` without expanding
  `EndpointCatalogEntry`.

Assumptions:
- Live end-to-end authentication against a real OpenCode Go subscription
  account has not been run in CI (no subscription key in test environment);
  wire compliance (`Authorization: Bearer`, `User-Agent: toas/0.1.0`,
  `x-opencode-session`) is verified against mock/loopback HTTP transports.

Unknowns:
- Whether OpenCode Go introduces additional rate-limit or usage-telemetry
  headers beyond standard HTTP 429 / Bearer / `User-Agent` /
  `x-opencode-session` in future console releases.

## Investigations

- Read the OpenCode Go subscription docs (linked in the source) to extract
  the concrete good-citizen requirements.
- Inspect TOAS's current transport/auth and session-id handling to see what
  is fixed vs. already configurable.

## Models / Forecasts / Risks

- Risk: bundling three concerns (Go subscription, UA spoofing, session-id
  strategy) into one implementation pass. The UA and session-id config
  surfaces are general and could land independently of the Go-specific auth.
- Risk: "good citizen" is undefined until the doc is read; do not guess the
  contract.

## Transformations

- Split out the general session-id / continuation-id strategy and KV-cache
  affinity surface into [261216-continuation-id-and-kv-cache-affinity.md](261216-continuation-id-and-kv-cache-affinity.md)
  (2026-12-16).
- Remaining candidate splits once the OpenCode Go docs are read: a
  Go-subscription auth slice and a general user-agent config slice.

## Evidence

Implemented (2026-12-17):
- Added transport-wide `User-Agent` config & spoofing surface under
  `LLMWirePolicy` (`llm.wire.user_agent`, `llm.wire.user_agents`, inline
  `[[llm.endpoints]] user_agent`, and `TOAS_LLM_USER_AGENT` env fallback),
  supporting arbitrary valid HTTP header strings (full spoofing), explicit
  per-endpoint override, and explicit suppression (`""` / `"off"`) without
  expanding `EndpointCatalogEntry` (`R0902` remains 13) or mutating
  unconfigured endpoints.
- Wired `Settings.llm_user_agent` into outbound HTTP headers for both
  `OpenAIDriver` (streaming & non-streaming) and `GeminiRESTDriver`
  (streaming & non-streaming), preserving native transport `User-Agent`
  defaults when unset or suppressed.
- Updated `[profiles.opencode-go]` in `src/toas/assets/config/provider_profiles.toml`
  with `user_agent = "toas/0.1.0"` alongside `continuation_carriers = ["header:x-opencode-session"]`
  and attributed profile-supplied `user_agent` in `/config show llm --sources`.
- Verified end-to-end `/config show llm --sources` output with an endpoint
  opting into `profile = "opencode-go"` showing
  `llm.wire.user_agents.opencode = toas/0.1.0    [source=asset:provider_profiles.toml:opencode-go]`.
- Added public-seam config, routing, and wire-header tests in
  `tests/test_config_provider_profiles.py` and `tests/test_user_agent_transport.py`.

## Decisions

- 2026-11-27 (PM triage): filed as inception. The UA-spoofing and
  session-id-strategy capabilities are recorded as open fronts because they
  are wanted independently of the subscription and likely have separate
  owners/slices.
- 2026-12-17 (implementation): placed `user_agent` / `user_agents` on
  `LLMWirePolicy` (and allowed inline `[[llm.endpoints]] user_agent` syntax
  via `config_assets.py`) to keep `EndpointCatalogEntry` within its 13-field
  `R0902` ceiling and keep `/config show --sources` attribution symmetric with
  `continuation.carriers`.

## Open Fronts

- Live-account smoke verification against an actual OpenCode Go subscription
  endpoint (optional operator validation).

## Next Actions

- Close task during coordinator integration after verifying full suite and
  ratchet update.

## Sources

- `Journal/inbox.md#2026-11-26` — "OpenCode Go Subscription Capability in TOAS"
- https://opencode.ai/docs/console/go/#where-can-i-use-it
