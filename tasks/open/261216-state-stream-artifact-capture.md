Filed as: 261216-state-stream-artifact-capture
FKA:
AKA: state fence stream artifact capture
Legacy index:

keywords: runtime, decomp, active, maintainability, artifacts

# Consolidate state-step stream artifact capture

State-step duplicates destination resolution and descriptor construction
for stdout and stderr. Verified at baseline `1a62bda3`: each copy separately
handles metadata produced by redirection, fallback writes, append mode, and
state labels. A change to just one copy can make a stream write to a different
artifact than the state descriptor names.

Share the destination-to-descriptor path while keeping stream-specific
payload extraction and stdout-before-stderr capture order. Preserve existing
redirection ownership, fallback writes, artifact IDs, and journal records.
Verify the existing state-step tests and compare actual CLI output, files,
and durable captures for a fence that redirects both streams.

The real `toas step` path confirmed a concrete failure at `1a62bda3`.
For an approved pending shell script with `out: artifacts/out.log`,
`append_out: true`, and `err: scratch`, the original tool payload already
holds both redirect destinations and IDs. State capture reinterprets the
outer rendered result as unredirected, appends its rendered status to
the stdout file, and records an empty scratch spill for stderr.

Use the executed payload's redirection metadata for the state artifact
descriptors. The verified acceptance case uses a `STATE` turn with one
pending `shell_script` that writes distinct stdout and stderr text, followed
by a `CONTROL /approve` turn. Start with an existing line in the stdout file
and verify a single append, a readable stderr spill, both durable capture
descriptors, and an unchanged submitted transcript.
