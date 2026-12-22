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
