Filed as: 261222-workspace-scope-survives-handoff
FKA:
AKA: workspace add survive handoff; workspace mode continuation
Legacy index:

keywords: runtime, implementation, active, correctness, authority, continuation

# Preserve workspace scope through transcript handoff

## Intent

When an operator compacts and continues a session, the new transcript must
retain the workspace roots and mode effective at the selected handoff, with
editable declarations consistent with the existing policy overlay. An older
handoff must not gain authority from a sibling or subsequent edit.

## Observed failure

Operator dogfood intake `tasks/in/261222-workspace-add-survive-handoff.md` reports
workspace changes vanish across handoff. Verified on `df1a5985` using a fresh
workspace and actual loopback `/compact`: `/workspace add "<external root>"`
succeeds, then `toas session continue --name ordinary` produces no workspace
policy. Appending `/cd "<external root>"` to the successor fails. An explicit
historical continuation can still access the root via its inherited ancestor
context, but presents no editable workspace declaration.

## Acceptance

- Ordinary and explicitly selected recorded handoffs carry the chosen scope,
  including removals, strict/unbounded mode, and roots with spaces.
- Editing the successor scope controls its first and subsequent steps; sibling
  and later branch changes do not grant access to a historical continuation.
- Verify an actual fresh-process `toas step` accessing an external authorized
  directory, and the refusal after removing the grant. Preserve predecessor
  bytes and the original journal prefix. Run the full project gate.

## Delivered

- The selected handoff's source-linked workspace scope is restored through the
  existing editable successor policy overlay. Absolute, shell-quoted path
  declarations preserve nondefault roots, strict/unbounded mode, and removal
  of the default root. Current continuation snapshots scope at the handoff
  before retained tail turns; historical continuation uses its selected lineage.
- `/compact` records effective workspace scope with its operator result,
  including direct declarations preceding the frontier. Normal and side-channel
  workspace execution in a successor respect its submitted scope rather than
  implicit predecessor grants. Predecessor transcript bytes and the prior
  journal prefix remain intact.
- Decided (cycle): Existing successor files created before this overlay are
  left as authored. Regenerate them from a recorded handoff or include the
  required `/workspace` declarations to carry scope explicitly.

## Verification

Actual loopback HTTP `/compact` followed by ordinary and historical CLI
continuation in fresh processes staged a `/workspace reset` and quoted
`/workspace add` for a sibling directory with a space in its name. Stepping
both restoration turns produced scope records. Subsequent `/cd` and an
assistant `read_file` returned the authorized file content in both successors.
Removing the declarations from a separate historical successor produced
`[ERROR] /cd: cwd outside allowed workspace roots` on both the main and help
channel surfaces. Predecessor bytes and the original journal prefix were
identical throughout. Captures: `/tmp/toas-workspace-handoff-final.txt`.

Regression coverage also exercises default-root removal, a removed grant,
strict/unbounded mode, later handoff after editing away inherited scope,
sibling interference, rejected line breaks, and actual relative `/workspace
add` after `/cd` with a same-named unrelated directory in the default root.
Retained post-handoff edits apply in the successor after its handoff overlay.

Final full `scripts/check.sh`: 5625 passed, nine skipped, 36,388 statements
at 100% coverage; timing gate, 17 acceptance tests, Ruff, mypy (230 source
files), workboard and design ratchet passed. Debt fell to 344.08. Native
Windows/MSYS and hosted CI remain unverified for this change.

## Release Note

Session continuation now carries the selected handoff's workspace roots and mode
in its editable policy overlay. Historical successors honor edited workspace
declarations without inheriting undeclared predecessor or sibling grants.
