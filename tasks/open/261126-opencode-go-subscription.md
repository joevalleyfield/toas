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

Facts:
- The source explicitly wants UA spoofing and session-id flexibility as
  features in their own right, not only as byproducts of Go support.

Assumptions:
- "Good citizen" means conforming to OpenCode's documented requirements for
  a Go subscription client; the doc link is the reference.

Unknowns:
- The exact auth/header/token contract OpenCode expects.
- What UA spoofing must support (free string? per-provider? header-level?).
- Which session-id strategies are wanted (stable, per-session, per-run,
  derived, operator-supplied, etc.).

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

Inception exit criteria:
- The OpenCode Go good-citizen contract is documented from the source docs.
- The current fixed vs. configurable surface for UA and session-id is
  mapped.
- The task can be split into concrete follow-ons (auth / UA / session-id)
  with a first slice scoped.

## Decisions

- 2026-11-27 (PM triage): filed as inception. The UA-spoofing and
  session-id-strategy capabilities are recorded as open fronts because they
  are wanted independently of the subscription and likely have separate
  owners/slices.

## Open Fronts

- Go-subscription auth/headers contract (needs the OpenCode docs read).
- User-agent spoofing config interface.
- Session-id strategy config interface.

## Next Actions

- Read the OpenCode Go subscription docs and extract the good-citizen
  requirements into this task.
- Map TOAS's current auth and session-id handling (fixed vs. configurable).
- Split into follow-on slices (Go auth / UA config / session-id config) and
  scope the first one; leave inception.

## Sources

- `Journal/inbox.md#2026-11-26` — "OpenCode Go Subscription Capability in TOAS"
- https://opencode.ai/docs/console/go/#where-can-i-use-it
