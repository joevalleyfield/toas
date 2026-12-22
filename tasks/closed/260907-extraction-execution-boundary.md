Filed as: 260907-extraction-execution-boundary
FKA:
AKA: extraction execution seam; intent workflow boundary; execution taxonomy
Legacy index:

Parent: `260823-projection-discoverability`
Related: `260906-extraction-help-facet`; `260803-tool-intent-ingress-separation`; `260829-action-intent-cluster-plan`

keywords: runtime, investigation, inception, extraction, execution, intent, authority, provenance

# Extraction/Execution Boundary

## Objective

Trace one representative mixed-intent recovery/execution path from candidate
extraction through the adjacent preview, adoption, authorization, and
execution transitions it actually traverses. Determine whether the current
configuration names and runtime ownership describe that path, or whether a
concrete non-help restructuring is warranted.

## Evidence already gathered

- The extraction help facet establishes candidate discovery, source-order and
  lane-boundary preservation, and non-execution as the extraction invariant.
- `extraction.intent_arbitration` affects execution-time candidate selection
  despite living under the extraction namespace.
- `extraction.shell_staging` and `extraction.projection_shape` affect the
  adjacent staging/projection transitions and must be considered where the
  representative path crosses them.
- Existing runtime records already preserve mixed-intent IDs, arbitration
  outcomes, replay candidates, and queue transitions; this task checks
  whether those records compose into a coherent operator path before proposing
  new records or config sections.

## Acceptance criteria

- Produce a compact boundary map for one representative mixed-intent path:
  extracted candidates → preview/selection → adoption or replay →
  authorization/queue where applicable → execution/result.
- Identify the owning runtime seam, state effect, authority requirement, and
  provenance at each traversed transition.
- Disposition `extraction.intent_arbitration`, `extraction.shell_staging`, and
  `extraction.projection_shape` in the context of that path: retain,
  rename/rehome, or defer with a reason.
- Decide whether an `execution` configuration domain is justified, or whether
  execution remains a behavioral/workflow topic with existing policy domains.
- Preserve the distinction between extraction, execution, and authorization;
  do not collapse them into one help topic or one runtime operation.

## Non-goals

- Do not implement new execution behavior or change authority semantics in
  this mapping task.
- Do not map every replay, queue, shell-staging, or projection-shape variant;
  follow only the transitions needed for the chosen representative path.
- Do not rename the public commands solely to resolve vocabulary discomfort.
- Do not create a universal help registry or broaden the asset migration.

## Verification

Use existing corpus records, runtime source, and targeted behavior tests. The
deliverable is a reviewed boundary/disposition note and a follow-on task only
if a concrete implementation seam is established.

## Disposition — 2026-12-22

Verified representative path: assistant offers a YAML inspection plan and optional bash fence; user submits `/extract`, adopts its candidate report, submits `/stage p1`, adopts emitted `/run p1`, repairs a failed read, and submits the retry. See [bounded source-reference recovery](261222-bound-source-reference-recovery.md) for the concrete defect and its closure.

| Transition | Owning seam | State and authority |
| --- | --- | --- |
| `/extract` discovery | `frontier_resolution.extract_frontier_assistant_candidates`; `operator_command_replay.handle_extract_command` | Normalizes eligible sources in order; report is an inert command result, with explicit `#dN` candidate IDs. No tool runs. |
| `/extract N` materialization | `operator_command_replay.handle_extract_command` | Emits an adopted USER candidate for subsequent submission; selected shape changes presentation. |
| `/stage p1` reference | `source_reference_operations.resolve_source_selections` and `_stage` | Resolves latest assistant source and emits `/run p1` as a proposed USER frontier, with source-reference selectors. Staging itself runs no tools. |
| `/run p1` submitted | `source_reference_operations._run`; step runtime user-context plan dispatcher | Operator supplies direct shell authority; non-shell tools retain capability validation and workspace constraints. Reference provenance records selection. Command request/result journal facts are separate from message events. No queue traversed in this path. |
| Failure and retry | `source_reference_operations._tail_selectors_for_failure`; `step_runtime` mixed-turn recovery | Failed operation remains editable; exact selected tail is visible. Adopting a retry authorizes its current operations. Durable prefix stays append-only. |
| Follow-up | `step --preview-request` | Read-only preview includes adopted results and current user question. No execution or state mutation. |

Decided (cycle): `extraction.intent_arbitration` is already retired by source-order dispatch; the historical evidence above is superseded. Retain `extraction.projection_shape` because it controls the materialized candidate representation (auto compact, shell if representable, otherwise YAML). Retain `extraction.shell_staging` for compatibility; it controls automatic projection of blocked assistant shell calls into editable USER intent, a neighboring projection transition outside this selected-reference path. Manual staging remains explicit. Neither setting needed migration or a new execution configuration domain to resolve the verified defect. A second materialization failure (a shell candidate with `cwd: nested` emitted `$ pwd` and executed at the root) justified a bounded representation fix in [lossless shell candidate projection](261222-lossless-shell-candidate-projection.md). Both auto and explicit shell shape now retain structured parameters using YAML when needed. Execution is a workflow and registry topic; authority remains in existing policy and workspace domains. Revisit naming only if actual configuration friction warrants a migration.

## Release Note

none
