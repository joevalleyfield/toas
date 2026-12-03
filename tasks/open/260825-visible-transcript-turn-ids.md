Filed as: 260825-visible-transcript-turn-ids
FKA:
AKA: visible turn ids; transcript node labels; LLM-hidden turn identifiers
Legacy index:

Parent: `260823-concept-graph-artifact-reuse`
Related: `260823-handoff-successor-focus-naming`; `260823-projection-discoverability`; `docs/notes/2026-10-04-transcript-decorators.md`; `docs/notes/2026-10-04-transcript-reference-contract.md`

keywords: transcript, surface, follow-on, projection, usability, contract

# Visible Transcript Turn IDs

Define transcript-facing human names and explicit references backed by
canonical identity, so users and editor or CLI surfaces can select a turn
without relying on cursor state or hidden global selection state. Human naming,
LCP comparison, and model-facing identification have separate contracts;
inference-profile defaults remain open.

## Motivation

Successor construction can recognize the latest valid handoff by walking
backward from the transcript frontier. Selecting an older valid handoff is a
useful fork affordance, but making that selection robust across Vim, CLI, and
other editors needs a visible, user-addressable turn identity.

Human decoration supports reading and reference authoring. Some model packets
need canonical identification or reference-content inclusion. Display choices
must not silently choose an inference profile or become graph-parent authority.

## Open Shape

- choose the visible syntax and placement without changing ordinary transcript
  readability;
- define whether IDs are stable event IDs, compact turn labels, or a separate
  transcript-local display identity;
- define how IDs survive branching, transcript edits, reconciliation, and
  successor replay;
- define how retained references carry targets after their definitions leave
  the visible transcript, including save/reopen and reconstruction behavior;
- define a source-preserving reference-aware LCP comparison form separately
  from model-facing marker projection and visibility cleanup;
- define profile-dependent identification and content-inclusion behavior
  without selecting a universal model-input default prematurely;
- define editor-neutral selection arguments and validation for operations such
  as choosing an older handoff;
- ensure selecting a turn is carried in the operation call and never persisted
  as a global current selection.

## Non-Goals For Inception

- changing the canonical event graph or message-event identity model;
- adopting a model-input identification default before its profile contract
  and stable allocation behavior are specified;
- adding cursor state, selected-node state, or an ambient editor selection to
  durable history;
- implementing every older-handoff operation that may eventually consume the
  affordance.

## Exit Criteria

A human naming/reference representation, retained-target lifecycle, comparison
form, branching/editing behavior, and stateless selection contract are
documented and tested. At least one consumer can pass an explicit turn identity
without creating global selection state. Model input follows an explicitly
defined packet policy rather than inheriting human decoration choices.

## Progress

- 2026-10-04: Explored expanding turn-IDs into a general transcript decorator
  architecture in `docs/notes/2026-10-04-transcript-decorators.md`, covering
  auditory loop ergonomics, world sequences, sibling lane collections, resonant
  turn derivation, and primitive composition.
- 2026-10-04: Refined that note through operator discussion: names stay useful
  within a working context while canonical IDs retain historical identity;
  LCP supplies branch context, and explicit prose/result references translate
  to canonical targets. State references require re-inclusion, while transcript
  packets may identify turns on demand or always for prefix-cache stability.
  The note supersedes universal LLM-inert and decorator-directed branching
  claims, separates confirmed direction from open syntax/storage/profile
  choices, and proposes task boundaries without opening implementation work.
  Validation: unique headings, local links, whitespace, fence balance, and
  task continuity metadata checked. Documentation-only change; runtime tests
  were not run.
- 2026-10-04: Added concrete transcript specimens (Section 11) to the design
  note, illustrating past-turn prose references (`[[bravo]]`), inert result
  block references carried into state (`[[cobalt]]`), in-place edits reconciled
  via LCP, and re-projection under fresh theme labels. Compared on-demand vs.
  always-present turn IDs for prompt-prefix cache stability.
- 2026-10-04: Formalized normative contract in
  `docs/notes/2026-10-04-transcript-reference-contract.md`, establishing the
  `[[handle]]` grammar, working-context resolution table, LCP primacy under
  editing, cache-stable `[t:N]` packet indexing, and content re-inclusion for
  state packets.

- 2026-10-04: Follow-up separates authored transcript, LCP comparison form,
  canonical reference evidence, and model-facing packet projection. Proposed
  retained bindings travel with the working context and fall back only when a
  current definition is absent. Proposed LCP compares exact literal spans and
  typed canonical targets, matches a prefix before assigning new suffix IDs,
  and preserves authored content. The contract records a lifecycle/comparison
  specimen matrix and keeps binding spelling, storage schema, typed-state
  boundaries, legacy adoption, and failure disposition open. Earlier default
  always-present IDs and blanket hidden-ID task language are superseded by
  candidate packet policies. No runtime code or implementation task changed.
  Validation: current `_lcp` probes confirm heading-only relabeling matches
  while body-reference relabeling diverges. Local links, numbered headings,
  whitespace, and fence balance pass; continuity/relationship fields and manual
  workboard sections are unchanged. Generated workboard synchronized. Full
  runtime suite not run for this documentation-only proposal.

## Older handoff continuation probe — 2026-12-03

Claimed the historical handoff consumer for an operator with two valid
handoffs in one working transcript. On baseline `6569c497`, three isolated
local CLI fixtures each made two `/compact` requests to a deterministic
loopback endpoint. Older handoff `n3` and newer handoff `n7` had separate
`compaction_projection` records. Each fixture preserved the source transcript
byte for byte and appended all journal transitions.

| Workflow | Successor body | Recorded parent and follow-up |
| --- | --- | --- |
| Continue the original transcript | Newer | `n7`. The first successor step descends from `n7`, and its projected model input includes the intervening source. |
| Save `toas transcript n3` and use `--predecessor` | Older | `n7`. The read-only projection leaves the journal intact. The first successor step descends from `n7`, and its projected model input contains both handoffs and the intervening source. |
| Step the saved projection with a `/pwd` frontier, then continue it | Older | Adoption creates `n8` as a child of `n3`. Continuation and the first successor step use that branch. Its projected model input excludes the newer handoff and intervening source. |

Actual CLI help listed predecessor-path selection. Both `session continue
--handoff n3` and `head n3` were rejected. The documented adoption path
uses two explicitly ordered operations, with the second reading the lineage
selected by the first. The requested one-operation selection remains open.
Before implementing it, define how one explicit handoff target selects both
the replay boundary and durable parent, which policy and config lineage
follows that target, and how CLI and Vim can validate the target without
changing ambient selection. This consumer can then be evaluated independently
of human display labels and model-packet markers.

Reproduction command in this checkout was `python3
/private/tmp/toas-older-handoff.f5boEa/replay.py "$PWD"`. Captured stdout,
successors, journals, projected model input, and six HTTP request bodies are
under `/private/tmp/toas-older-handoff.f5boEa/replay-silu5t5a`. This was a CLI
and documentation probe. The full suite and Vim/daemon parity were untested.

## Historical continuation request — proposed contract

An operator inspecting the first of two adopted handoffs should be able to
continue from it in one operation. An explicit request needs one validated
handoff identity in the workspace journal. That identity determines the replay
boundary, the parent recorded for the successor, and the lineage used to
resolve session policy and config. CLI and Vim should report the same resolved
identity and durable outcome. A read-only preview should report it too. The
accept request must carry the same identity when Vim prompts for a name between
preview and creation.

For a first consumer, use the exact canonical assistant message ID in the
request's workspace, validated against its recorded compaction projection and
source lineage. The history readers also accept prefixes and display handles.
Those tokens need an unambiguous resolution contract before they can authorize
a write. Cursor movement, a head switch, or another append elsewhere in the
workspace cannot change which handoff an explicit request resolves. If the
selected history or required provenance is unavailable, explain the refusal
before creating a successor or appending a record.

### Proposed acceptance evidence

| Operator action | Evidence to check |
| --- | --- |
| Select older handoff H1 when newer H2 is current | The result identifies H1. The successor replays the scoped compaction command, optional visible prompt or preceding graph according to the existing option, and H1. A historical selection cuts the source conversation at H1. Fresh restoration text follows the applicable rotation contract and stays editable. The journal appends one successor relation with parent H1. The source file and prior journal bytes are intact. |
| Preview H1, step an unrelated sibling, then accept H1 | The preview leaves files and journal intact. Acceptance resolves the same H1 or reports an explicit stale-input refusal if required source evidence changed. The first fresh step of the successor binds to the recorded H1 even if the sibling is still newest and H1 is outside its ancestry. Inspect the first new durable parent and projected model input as well as the successor file. |
| Select H1 across different grants, config, and model selection | Give H1 and H2 distinguishable adopted grants, timeout values, and model targets. Verify which values the selected seed, policy overlay, restoration recipe, and first real successor step use. Record explicit sources. When resolving historical session values, later and sibling declarations contribute no changes. Use the current file-backed config and workspace constraints for the proposed first slice. |
| Supply a non-handoff, unknown ID, ambiguous handle, or conflicting workspace or predecessor evidence | Give a targeted refusal and leave source, journal, successor files, and selection intact. Cover a lookalike handoff copied into a transcript without matching durable compaction evidence. Resolve a bare canonical ID only in the request workspace. Refuse a workspace mismatch when supplied workspace binding or source evidence establishes it, since IDs can repeat across journals. |
| Omit the historical target | Preserve current latest-handoff behavior, including predecessor-path and tail options. Exercise the existing busy-run and pending-queue refusals for the explicit form too. Successful creation does not run restoration commands or call a model. |

Run the successful case through local CLI and the Vim request path. In
particular, inspect the Vim suggestion and acceptance payloads and check the
actual successor and journal suffix after a fresh step. A correct
`session_successor` record alone is insufficient. The step currently starts
from the latest message lineage and applies the saved parent only if it appears
there. The successor's path and recorded parent need to drive initialization
before that lineage is built. The present policy reducer also consults
`session_successor` boundaries, so cover a sibling continuation after H1
and prove policy resolution without folding in that other successor.

### Operator decisions before implementation

- Confirm what historical execution authority carries forward. The proposed
  starting point uses current file-backed config and constraints plus session
  settings and adopted declarations through H1. A grant present at H1 and
  later removed on the original branch would be restored in the new branch
  under that interpretation. Decide whether such historical grants can carry
  forward directly or need fresh adoption. In both cases the recorded sources
  and first effective policy should be visible. Config and targets referenced
  by the older lineage can have changed or disappeared from current files.
  A missing selection needs a visible error or a deliberate operator choice.
- Confirm the source contract for an explicit target. Choose between a
  workspace-journal target that can produce a successor without the original
  source file, and an explicit predecessor path whose saved prefix must
  match the target's durable evidence. The path currently supplies a title,
  directory, newline convention, and replay turns. An implementation needs
  a declared source for those fields and a rule for edited source. The
  canonical request identity is independent of the eventual CLI option
  spelling and human turn-label syntax.

### Baseline checks — 2026-12-03

At `650b025b`, the existing CLI carries a predecessor file, name, and two
replay switches. Vim uses the runtime `session_continue` request twice and
carries the options to both calls. Neither accepts a handoff identity. The
runtime scans the predecessor file for replay and resolves head-linked config
and model selection using the latest durable lineage. Shell grant resolution
also reads the adopted declarations in the supplied predecessor.

- In a two-handoff replay with genuine CONTROL declarations, H1 at `n4`
  added `uname`. H2 at `n9` removed it and added `whoami`. Default
  continuation used H2 and staged and advertised `whoami`. A read-only H1
  projection supplied as predecessor staged and advertised `uname` but
  recorded parent `n9`, and projected model input included both handoffs
  and newer-only source. Stepping the saved H1 projection before continuing
  created `n10` under `n4` and got H1's policy and model input on that
  branch. Three local fixtures and six deterministic requests are in
  `/private/tmp/toas-handoff-policy-261203/replay-hj27ke39`.
- A separate live CLI probe saved the read-only `n3` projection, set the
  session shell timeout to 31 at `n8` on the original line, then continued
  from the saved file. The successor rendered the older handoff and staged
  the later timeout, and its journal relation named `n8` as parent. The
  original transcript bytes and journal prefix were intact. Three fresh CLI
  processes issued zero model requests. See
  `/private/tmp/toas-continuation-config.is05lq`.
- Starting with the prior genuine two-handoff journal, a fresh CLI
  continuation recorded `n7` as parent. Stepping a different transcript
  then created sibling `n8` under the root `n0`. First stepping the saved
  successor appended `n9` under `n0`, despite the relation naming `n7`.
  This occurs on current continuation without an explicit historical
  selector. It also identifies a requirement for the first historical
  consumer. The original transcript and journal prefix stayed intact, with
  no model requests in the three fresh CLI processes. See
  `/private/tmp/toas-continuation-binding.MVLEtM`.

The separate in-flight restoration compactor work makes the config source
visible in another way. When that work lands, use different compactor settings
on the two lines and inspect the staged command. This brief records
requirements and CLI evidence. Runtime changes, full checks, and daemon/Vim
parity remain outstanding.

The operator guide now advises taking the first successor step before stepping
a different branch. The sibling replay establishes the limit of the current
workflow even when the recorded continuation parent is correct.
