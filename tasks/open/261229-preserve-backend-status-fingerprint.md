Filed as: 261229-preserve-backend-status-fingerprint
FKA:
AKA: preserve backend status fingerprint
Legacy index:

keywords: active, runtime, implementation, correctness, backend, lifecycle, rpc

Related: `260614-backend-lifecycle-identity-stale-config`; `260614-architecture-follow-through-coordination`

# Preserve backend status fingerprint

## Intent

Report stale startup configuration on the owning host and daemon.

## Verified on bf58e72b

An operator edits the managed backend command and checks whether the
running process needs a restart. The daemon reports `running` even when
the same process is `stale` on a second start. This contradicts the status
contract in the closed identity task.

From a POSIX shell with TOAS installed, use a disposable workspace and
run these commands promptly so the test process stays alive.

```sh
set -e
cd "$(mktemp -d)"
mkdir .toas
export TOAS_RPC_MODE=on
cat >toas.toml <<'TOML'
[backend]
mode = "managed-local"
[backend.managed_local]
command = ["sleep", "15"]
TOML
toas daemon start
trap 'toas backend stop; toas daemon stop' EXIT
toas backend start
toas backend status
sed 's/"15"/"16"/' toas.toml >new.toml
mv new.toml toas.toml
toas backend status
toas backend start
```

Observed both status calls returned `backend mode=managed-local status=running`
with the same PID. The last start returned `status=stale` with that PID.
The stdio host reproduces this with protocol version 1, a managed-local
payload with the same command and absolute workdir, and fingerprints A
on start and B on status and repeated start. Both the top-level status
and status envelope say running on the changed request.

## Next action and acceptance

The CLI computes the fingerprint in `cli_async_commands.backend_payload_from_config`.
`runtime/request_handlers.py` drops it on status and the daemon and host
reconstruct a request with only mode and workdir. Carry the resolved
identity through both adapters to `ModelBackendLifecycle.status`. Check
that a valid unchanged request stays running, and a changed one reports
stale with restart guidance and the original PID in the CLI and the
owning host's response. Verify envelope precedence, legacy requests
without a fingerprint, external mode, explicit stop and restart.
Status must remain read-only. A fresh local CLI instance has no shared
process registry. Cross-process discovery is outside this task.
