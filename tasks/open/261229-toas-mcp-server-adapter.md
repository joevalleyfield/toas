Filed as: 261229-toas-mcp-server-adapter
FKA:
AKA: toas mcp server adapter
Legacy index:

keywords: active, feature, transport, implementation, contract, mcp, server, host-bridge

Related: `260509-alternative-operator-frontends`; `260626-transcript-parallelism-design-pressures`; `261204-skill-delegated-isolated-inference`; `261126-toas-offline-runner`

# TOAS MCP server adapter

## Intent

Expose TOAS as a policy-gated MCP server over the existing host bridge and operator API seam so external agents and clients can inspect and drive TOAS transcripts.

## Context & Motivation

TOAS now has a mature warm session host (`toas host serve --stdio-json`),
parallel control-plane (`toas board`), bounded offline runner
(`toas offline run`), isolated skill delegation (`delegate_skill`), and a
proven thin protocol-adapter pattern in `src/toas/lsp/` (see
`src/toas/lsp/host_bridge.py`).

Exposing TOAS as an **MCP server** (outbound) lets frontier agents
(Antigravity, Claude Code, Codex) and MCP-capable clients inspect TOAS
transcripts/board state and dispatch policy-gated local-model work without
shelling out to CLI commands and scraping stdout.

This is the cleaner, smaller half of bidirectional MCP to land first because
the underlying host bridge, `operator_api`, and `.toas/policy.py` enforcement
already exist and require no prompt-budget or tool-rendering changes.

## Design Boundaries & Invariants

- **Transport adapter, not a semantic fork:** Follow the `src/toas/lsp/`
  ownership boundary (`docs/runtime-ownership.md`, `src/toas/lsp/host_bridge.py`).
  All runtime semantics remain in `src/toas/runtime/` and `operator_api.py`.
- **Explicit authority separation (critical):** An external agent calling TOAS
  over MCP is **not** a human typing `$ ...` or `USER /run`. MCP-driven
  execution must default to **policy-gated authority** (subject to
  `.toas/policy.py` and bounded budgets), surfacing `permission_block` to
  `toas board` for explicit human approval rather than silently bypassing
  workspace policy.
- **Minimal, high-leverage surface (do not mirror 40 CLI commands):**
  - *Read-only MCP Resources:* `toas://board`, `toas://session/<path>`,
    `toas://claims/<path>`, `toas://outline/<path>`, `toas://events/<head>`.
  - *Bounded MCP Tools:* `toas_board`, `toas_step` / `toas_offline_run`,
    `toas_delegate_skill`, `toas_cancel`, `toas_continue`.
- **Clean lifecycle:** Support stdio MCP transport first with deterministic
  owner-PID / EOF host teardown (matching `toas lsp`).

## Open Design Decisions

1. **Workspace scoping:** Single `--workdir` per MCP server process vs.
   explicit `workdir` parameter per tool/resource call (or `--workdir` default
   with explicit override).
2. **Exact v1 tool/resource subset:** Confirm the minimal first slice (e.g.,
   read-only board/session/claims inspection + `offline_run` / `delegate_skill`
   / `cancel`) before expanding.
3. **Packaging & dependency boundary:** Whether to use the official Python
   `mcp` SDK (optional extra or core dependency) or minimal JSON-RPC framing
   reusing `src/toas/lsp/framing.py` patterns, and whether to expose via
   `toas mcp serve`.

## In Scope (Requirements Parent)

- [ ] Settle open design decisions (1–3) and split into bounded implementation
      follow-ons.
- [ ] Follow-on 1: Minimal stdio MCP server (`toas mcp serve`) over
      `SubprocessHostBridge` / `operator_api` with read-only resources
      (`board`, `session`, `claims`, `outline`).
- [ ] Follow-on 2: Policy-gated action tools (`offline_run` / `delegate_skill`
      / `step` / `cancel`) with explicit authority tests proving `.toas/policy.py`
      cannot be bypassed by MCP callers.

## Out of Scope

- Exposing every TOAS CLI subcommand as an MCP tool.
- Allowing external MCP callers to silently exercise human-only `/approve` or
  unbounded shell authority by default.
- Inbound MCP client support (tracked separately in
  `261229-toas-mcp-client-adapter-for-inbound-external-tools`).

## Acceptance Criteria

1. Design decisions (1–3) are settled and bounded follow-on tasks are opened
   or landed.
2. An external MCP client can connect over stdio, inspect board/session/claim
   state, and run a bounded policy-gated step or delegation with durable
   `events.jsonl` recording and clean process teardown.
3. Tests verify authority separation (`.toas/policy.py` fail-closed behavior)
   and preserve `./scripts/check.sh` invariants.
