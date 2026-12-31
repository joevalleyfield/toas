Filed as: 261229-toas-mcp-server-adapter
FKA:
AKA: toas mcp server adapter
Legacy index:

keywords: historical, feature, transport, implementation, contract, mcp, server, host-bridge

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

## Decisions (cycle)

1. Pin one trusted workspace per `toas mcp serve` process (`--workdir`,
   default current directory). Launch grants the client read access to
   the advertised material. Keep workspace selection out of requests.
2. Start with board, saved session, outline and branch claims. Use TOAS
   inspection APIs directly and the normal board observer selection.
   A newly spawned private host would see its own live runs. The client
   needs the workspace's existing observer and its visibility limits.
3. Use a small dependency-free MCP stdio adapter for this subset. MCP
   uses newline-delimited UTF-8 JSON-RPC, while LSP uses Content-Length.
   Revisit SDK packaging when actions need concurrent cancellation.

## In Scope (Requirements Parent)

- [x] Settle design decisions and split bounded follow-ons.
- [x] [Workspace inspection](261230-mcp-workspace-inspection.md).
- [x] [Policy-gated dispatch](261230-mcp-bounded-dispatch.md).

The [stdio resource and dispatch contract](../../docs/capabilities.md#inspect-a-workspace-over-mcp)
now covers board, saved transcripts, outline, agreed branch claims, and
bounded policy-gated `toas_offline_run` / `toas_run_status` / `toas_cancel`
dispatch with explicit human-review blocks and fail-closed `.toas/policy.py` enforcement.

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

## Release Note

none
