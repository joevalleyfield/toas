Filed as: 261229-toas-mcp-client-adapter-for-inbound-external-tools
FKA:
AKA: toas mcp client adapter for inbound external tools
Legacy index:

keywords: inception, feature, runtime, implementation, contract, mcp, client, policy, tools

Related: `261229-toas-mcp-server-adapter`; `261204-skill-delegated-isolated-inference`

# TOAS MCP client adapter for inbound external tools

## Intent

Allow TOAS sessions to invoke external MCP server tools with lazy capability advertisement, compact auto-spill output, fail-closed policy gating, and warm host lifecycle.

## Context & Motivation

Today every model-addressable capability in TOAS is hand-maintained in
`src/toas/tools_cluster/` at 100% statement coverage. Connecting TOAS as an
**MCP client** (inbound) lets local models use external capabilities
(code intelligence/LSP, browsers, databases, issue trackers, domain tools)
while keeping TOAS's durable history (`tool_request` / `tool_result`),
compact tool-output protocol, and branch-projected policy intact.

Naive MCP clients actively degrade weaker local models (27B–35B) by dumping
dozens of verbose JSON schemas into every prompt and returning huge raw JSON
payloads. TOAS already has the right primitives to avoid those traps, so this
task defines the contract and sequencing before implementation.

**Sequencing posture:** Keep this in `inception` until either
`261229-toas-mcp-server-adapter` lands or one concrete external MCP server
consumer is selected to drive the policy and advertisement contract from real
usage rather than speculation.

## Design Boundaries & Invariants

- **Opt-in, lazy capability advertisement:** Namespace external tools as
  `mcp.<server>.<tool>` and never dump all configured servers into every
  prompt by default. Gate advertisement through `capability_advertisement`
  profiles / branch config and on-demand `capability_help` discovery.
- **Compact tool output + auto-spill:** Route every MCP tool response through
  TOAS's compact tool-output protocol (`tool_request` / `tool_result` durable
  records + automatic scratch spill for large payloads) so verbose MCP JSON
  does not pollute `session.md`.
- **Fail-closed policy gating (`.toas/policy.py` extension):**
  `docs/executable-policy.md` currently models subprocess requests (`argv`,
  `launch_argv`, `cwd`, `env`). MCP tool calls require a distinct fail-closed
  policy surface over `(server, tool, arguments)`—kept separate from MCP
  server-spawn configuration—and `delegate_skill` must be able to narrow or
  exclude MCP tools just like built-ins.
- **Warm process lifecycle:** Persistent stdio MCP servers should live inside
  warm `toas host` / `toas daemon` sessions (with deterministic teardown) to
  avoid cold-starting heavy servers on every step; one-shot `TOAS_RPC_MODE=off`
  calls should define explicit fallback semantics (spawn-per-step or HTTP-only).

## Open Design Decisions

1. **First real consumer:** Pick one concrete external MCP server to validate
   the end-to-end UX (schema size, spill behavior, policy ergonomics) before
   generalizing.
2. **`.toas/policy.py` MCP matcher API:** Exact request dataclass and matcher
   export shape (e.g. `mcp_matchers` alongside `prefix_matchers`) while
   preserving fail-closed default and `TOAS:USER` / `CONTROL` authority
   separation.
3. **Config & discovery schema (`toas.toml`):** Server definitions (stdio
   command/env vs. Streamable HTTP URL), branch-local enable/disable, and
   `capability_advertisement` wiring.
4. **One-shot CLI (`TOAS_RPC_MODE=off`) behavior:** Whether stdio MCP servers
   are spawned per step, require warm host/daemon, or support both.

## In Scope (Requirements Parent)

- [ ] Select one concrete external MCP server consumer and settle design
      decisions (1–4).
- [ ] Split into bounded follow-ons: (a) config + warm host client lifecycle,
      (b) `.toas/policy.py` MCP matcher + `delegate_skill` narrowing, (c) lazy
      advertisement + compact output/auto-spill integration.

## Out of Scope

- Unbounded auto-discovery/advertisement of all MCP server tools into the
  default prompt envelope.
- Bypassing `.toas/policy.py` or durable `tool_request` / `tool_result`
  recording for MCP calls.
- Outbound TOAS MCP server (tracked in `261229-toas-mcp-server-adapter`).

## Acceptance Criteria

1. One concrete external MCP server consumer and design decisions (1–4) are
   documented and agreed.
2. Follow-on implementation tasks have explicit runtime, policy, and
   host-lifecycle ownership boundaries and test stories.
