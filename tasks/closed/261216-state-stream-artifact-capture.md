Filed as: 261216-state-stream-artifact-capture
FKA:
AKA: state fence stream artifact capture
Legacy index:

keywords: runtime, hardening, historical, maintainability, artifacts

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

## Resolution

State capture now reads the existing stream targets and IDs from the
execution payload when the executor already redirected the streams. Both
streams use one descriptor path, with separate extractors and the existing
stdout-first capture order. Decided (cycle) to reuse the payload's redirect
flags for mixed states as well: the redirection writer handles any stream
whose flag is still absent without repeating the completed stream.

Verified the public state-step regression failed at baseline on the duplicate
append. Three fresh CLI runs verified stdout append with stderr scratch,
stderr append with stdout scratch, and file overwrite on both streams.
They checked exact output bytes, ordered journal descriptors, absence of
empty scratch files, preservation of the submitted transcript, and a
read-only preview after adopting the emitted result. The metric ratchet fell
from 487.95 to 484.99, resolving three ceilings and lowering two.

## Release Note

State-step now reuses existing stdout and stderr redirects when capturing
artifacts. An approved fence appends output once and the stderr artifact
points to the original stderr bytes.
