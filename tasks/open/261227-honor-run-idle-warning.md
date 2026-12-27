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
