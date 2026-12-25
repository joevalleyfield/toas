Filed as: 261225-ingress-blocked-channel-and-authority-conformance
FKA:
AKA: blocked channels; executable fences; explicit user authority; shared conformance
Legacy index:

keywords: runtime, investigation, active, contract, ingress, authority, parity

Parent: `260803-tool-intent-ingress-separation`
Depends on: `261224-independent-tool-ingress`; `261225-preserve-continued-plan-progress`

# Compare blocked native channels, executable fences, and explicit user authority

## Intent

Verify and reconcile conformance across TOAS ingress and authority boundaries
for the same underlying action from `session.md` through `events.jsonl` and
the next model request (`toas llm-input --envelope` / `llm_call.payload`):

1. **Blocked native channels and executable text alternatives**:
   - Native channel blocked/suppressed via `capability_advertisement.lane`
     (`text-callable` / `none`), `extraction.model_tool_acceptance` (`text` /
     `none`), empty `native_tools`, or a provider HTTP 400 rejecting native tool
     schemas followed by explicit text fallback.
   - Equivalent text encodings (`yaml`, `json` / `json exec`, `python exec
     toolset=toas`, XML `<tool_call>`, `bash exec`, `python exec` fences).
   - Compare staging vs inertness, suppression/fallback diagnostics, and
     next-request projection (textual vs correlated native).
2. **Assistant grants vs explicit user authority**:
   - Compare allowed and grant-gated/workspace-bounded actions across assistant
     turns (native `exec`/`shell_script`, YAML/JSON/toolset/XML, `bash exec` /
     `python exec`, `/run pN --bounded`, `toas flip-view`) and explicit user
     authority (`USER` `$ ...`, `USER` `bash exec` / `python exec`, `USER`
     `json exec` / `yaml`, `USER /run pN`, `CONTROL /run pN`).
   - Verify source attribution, normalized operands, authority/grant enforcement,
     first-failure / denial recovery and retry authority, durable
     `tool_request`/`tool_result`/`command_request`/`command_result` records,
     and next-request projection.

## Acceptance

- Fresh CLI runs (`TOAS_RPC_MODE=off toas step`, `toas llm-input --envelope`,
  `toas flip-view`) with loopback endpoints establish behavior across blocked
  channels, executable fences, and assistant vs user authority.
- Any conformance defects, normalization mismatches, authority leaks or false
  denials, recovery discrepancies, or next-request projection bugs found in
  these seams are fixed with regression tests through public seams, keeping
  `docs/capabilities.md` and `tasks/open/260803-tool-intent-ingress-separation.md`
  aligned.
- Any genuine product/authority design tension requiring operator direction is
  recorded explicitly without inventing unrequested policy.
