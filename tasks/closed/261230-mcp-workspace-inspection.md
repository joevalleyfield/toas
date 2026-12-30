Filed as: 261230-mcp-workspace-inspection
FKA:
AKA: MCP stdio resources
Legacy index:
keywords: transport, implementation, historical, usability, mcp, board, projection
Parent: `261229-toas-mcp-server-adapter`

# Inspect a TOAS workspace over MCP

## Intent

Connect a local MCP client to a single trusted workspace and inspect the
board and a saved transcript with its outline and recorded claims. Use
the parent decisions and the existing TOAS projection and observer seams.

## Acceptance

- Launch `toas mcp serve`, negotiate stdio, discover and read resources,
  refresh after a saved edit and exit on EOF. Document client setup,
  visibility, trust and the exact resource contract.
- In two files with distinct `/claim set source` control turns, step each
  with `toas step --session <path>`. Reading the first must show its own
  claim even after the second becomes latest. Expose incomplete alignment
  and avoid attributing unrelated claims to drafts.
- Compare the outline and board to their CLI counterparts. Test Unicode,
  unavailable resources, invalid and out-of-workspace paths and a pending
  executable frontier. Inspection must leave transcript and journal bytes
  intact and never execute the frontier. Verify via a real stdio client
  and the full project gate.

## Delivered

Decided (cycle) to list concrete resources for saved TOAS Markdown files
under `.toas/`. Claims follow the agreed message prefix and fold inherited
deltas. Board observers and claims read the published hot journal without
recovering staged rollover. See [client setup and visibility](../../docs/capabilities.md#inspect-a-workspace-over-mcp).

Verified through a subprocess stdio client and the CLI. The first saved
file retained its Unicode claim after a sibling step. An unstepped claim
and shell frontier left journal and input bytes unchanged. Tests cover
ambiguous and inherited claims, malformed messages, confinement and EOF.
A live daemon returned the same observer and ready run as the CLI while
the staged carryover stayed intact. Verified outline parity and clean EOF.

## Release Note

Use `toas mcp serve --workdir <workspace>` to inspect a local board, saved
transcripts, outlines and branch claims from an MCP client. Board reads
now leave staged rollover files untouched.
