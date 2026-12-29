Filed as: 261229-route-toasrecoverystate-over-warm-host-daemon-rpc
FKA:
AKA: route toasrecoverystate over warm host/daemon rpc
Legacy index:

keywords: active, perf, vim, rpc, recovery

# Route ToasRecoveryState over warm host/daemon RPC

## Intent

Move Vim ToasRecoveryState checks onto the persistent host/daemon channel (with CLI fallback) to avoid spawning a fresh toas recover subprocess on every recovery probe, especially on Windows/Trellix/MSYS.

## Delivery

The editor compares live text with the selected surface and optional exact
run using the hot journal. All three step commands check the current buffer
before writing, stripping markers or truncating. A ready input or failed
comparison stops admission. Step-here checks the cursor prefix if a draft
hides the completed input. An adopted result can branch intentionally.
Recovery remains explicit.

## Verification

Vim and Neovim reopened the submitted shell command, refused a repeat at
the cursor, recovered the result and executed a new command once. Both
warm transports preserved the journal prefix. Tests cover a busy host,
explicit buffer and run selection, CRLF, markers, divergence, adoption,
cancelled retries and fallback. The batched Vader runner uses a temporary
workspace so mocked steps cannot consult the checkout journal. With a
762,690-byte disposable journal, all 42 specs took 2.28 s after isolation
and 10.43 s before.

## Release Note

Vim and Neovim check recovery through the persistent host or daemon.
`:ToasStepHere` now stops before replaying a ready input, and all three
step commands stop when the comparison fails.
