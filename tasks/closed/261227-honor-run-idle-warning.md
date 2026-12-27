Filed as: 261227-honor-run-idle-warning
FKA:
AKA: producer health timing; idle severity
Legacy index:
Parent: `260811-activity-health-telemetry`

keywords: runtime, config, implementation, follow-on, correctness, async, watch, stream

# Honor each run's idle warning threshold

## Intent

An operator waiting for a model's first token should see the warning severity
chosen when the run started, even if another run uses a different policy.

## Verified on cc05617d

In a new workspace, put `## TOAS:USER\n\nhello\n` in `.toas/session.md`.
Configure an OpenAI-compatible streaming endpoint that holds its first token.
Use this `.toas/config.toml`:

```toml
[health_timing]
profile = "patient"
idle_warning_ms = 0
```

With `TOAS_RPC_MODE=auto` and `TOAS_ASYNC_BACKEND_MODE=rpc`, run
`toas daemon start` and `toas step --async`. While the response is held,
call `toas.rpc_client.rpc_request` for `watch` and `stream_read` with
`{"run_id": "<id>", "mode": "follow", "timeout_s": 0.01}`. Both reported
idle/info at 321 ms, sequence 3, zero answer bytes. Zero should warn immediately.
The config merge drops the policy and both store reads use the default.

## Acceptance

Preserve file and session values in config inspection and save/load. Resolve
the explicit threshold, profile or default at async startup. Check both reads
on a delayed first token, across config edits and new runs, with stable cursors
and journal bytes on polls, intact terminal delivery and an append-only prefix.

## Delivered

The first aligned ordinary, channel or state step pins the resolved profile
in the active run. Both readers use one health builder. Reads during initial
synchronization use the default until alignment finishes. The profile and
explicit timing fields survive merges and saves. Aligned loads now reuse
the recorded adjacent resolution, as restep replay already did.

## Verification

The public CLI test checks sources, zero, explicit fields, an omitted
field, a fresh file load and same-branch session set and load. Async tests
hold the first token across config edits and sibling runs, including a
return to an older branch. They check both readers, stable sequences and
journal bytes, one terminal event and unchanged submitted transcripts.

With a live daemon and delayed HTTP stream, both readers reported warning
at 378 ms for zero, info at 5,286 ms for patient and warning at 5,119 ms
for default. Repeated reads held sequence 3 with zero answer bytes. Channel
and state waits warned at 244 and 328 ms. All completed with terminal/info,
and the journal retained its prefix. The full eight-worker check passed
after isolating the named state handle test, which had read the checkout's
live journal instead of using its temporary workspace.

## Release Note

Async watch and stream reads honor each run’s configured idle warning window.
Config inspection and save/load preserve health profiles and explicit values,
including zero. Vim and host delivery timeouts keep their own settings.
