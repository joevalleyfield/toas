Filed as: 261230-mcp-workspace-inspection
FKA:
AKA: MCP stdio resources
Legacy index:
keywords: transport, implementation, active, usability, mcp, board, projection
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
