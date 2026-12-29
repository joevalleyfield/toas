Filed as: 261229-route-toasoutline-over-warm-host-daemon-rpc
FKA:
AKA: route toasoutline over warm host/daemon rpc
Legacy index:

keywords: active, perf, vim, rpc, outline

# Route ToasOutline over warm host/daemon RPC

## Intent

Move Vim :ToasOutline refreshes onto the persistent host/daemon channel (with CLI/job fallback) to avoid spawning a fresh toas subprocess and cold-importing Python modules on every outline refresh, especially on Windows/Trellix/MSYS.

## Delivery

Manual and debounced Vim refreshes use the live source text over the host
or daemon. Automatic replies and CLI jobs apply only to the current request
and source revision. The sidebar keeps cursor tracking and source jumps.

## Verification

Vim and Neovim outline integration tests covered depth, turn toggles,
unsaved edits, navigation, and fallback. A live editing probe recorded
zero outline subprocesses on either warm transport.

## Release Note

Vim and Neovim refresh the outline through the running host or daemon,
with CLI fallback for older or unavailable transports.
