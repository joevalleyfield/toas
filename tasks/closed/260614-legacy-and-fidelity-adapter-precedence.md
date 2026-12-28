Filed as: 260614-compatibility-domain-truth-precedence
FKA: 260614-compatibility-domain-truth-precedence
AKA: envelope legacy precedence; domain truth precedence; compatibility response truth; fidelity lowering adapters; legacy field retirement
Legacy index:

keywords: transport, implementation, historical, architecture, legacy, protocol, envelope, truth, adapter, fidelity

# Legacy And Fidelity-Adapter Precedence

Parent: `260614-architecture-follow-through-coordination`

## Intent

Keep domain outcomes and complete event streams authoritative. Identify
temporary fields by their callers and retirement conditions. Name deliberate
limits at presentation edges so they cannot redefine activity completion.

## Completed 2026-12-28

The [protocol contract](../../docs/protocol-notes.md#read-windows-and-display),
[host framing](../../docs/protocols/vim-host-stdio.md#stream_subscribe-lifecycle-frames)
and [terminology](../../docs/terminology.md#protocolstreaming-terms) now
state the precedence rules. This is a contract for individual readers.
Transport equivalence certification remains a separate question under `676`.

| Operation | Owner and precedence | Reason to retain an edge view |
| --- | --- | --- |
| Backend lifecycle, step admission, cancel | Runtime result feeds both daemon response shapes. CLI uses the envelope when present and falls back to top-level fields. | Legacy fields serve current callers pending migration. |
| Watch and replay | Event sequence controls replay. The CLI reads nonempty watch envelopes first, then event entries. Output character counts wake readers. | Live stdout labels provisional text and its replacement because printed bytes cannot be edited. |
| Stream reads | An event list, including an empty one, governs display. The demo reports a missing list as a protocol error. | Older cumulative `out` is ignored. The watermark includes both progress and projection. |
| Vim and LSP | A rendered projection supersedes provisional output for that turn. Vim manual follow defers provisional chunks. LSP uses the rendered block at finalization. | Editors can replace in-place text. Unprojected runs retain the fallback text. |
| Completion | `run_done` or terminal outer status closes the activity. Child endings carry their own status only. A complete push reports the outer status, with observed `run_done` as evidence when omitted. | A quiet window ends a subscription request. Renew at the greatest delivered sequence, even after an empty window. |

The [projection and terminal precedence](261227-stream-projection-and-terminal-precedence.md),
[read cursor](261227-stream-read-cursor-fidelity.md) and
[aggregate retirement](261228-retire-stream-read-aggregate.md) slices
established the producer contract. Inspection of all 16 release tags from
`0.0.0.0` through `0.0.15.0` found `events` and `status` on every
`stream_read` producer. Normal LLM completion already included `run_done`
in the first tag. Its exception path could end with `error` and `llm_done`
alone, but outer status was `failed`. Terminal status alone remains sufficient.
The demo's aggregate-only input and absent-status child completion paths had
only stale fixtures. Both are retired. Producer events and stable carrier
fields remain available to existing clients.

## Operator evidence

In a disposable workspace, write `.toas/session.md` with this content.

```markdown
## TOAS:USER

$ printf one; sleep 1.25; printf two; printf x >> effects
```

Run `TOAS_RPC_MODE=off TOAS_STREAM_STDOUT=1 python -m toas.cli_demo_async_client --subscribe --read-timeout-s 0.4 --max-seconds 8 --host-cmd toas host serve`
with the project environment activated and `toas` on PATH. On `f876e884` three renewals
replayed the start and first progress, making one execution look like four.
The demo and LSP now share a cursor for delivered events and outer status.
The demo traced each event once across three renewals. Fresh `toas recover
<run_id>` returned the submitted command and one `onetwo` result. Adopting
it and stepping a new `$ printf y >> effects` preserved the journal prefix
and produced exactly `xy`. A timed double cancel reported cancellation with
only `x` written. A refused loopback model connection reported failure.

## Release Note

The async demo resumes subscriptions after quiet windows without replaying
earlier events. A model answer ending alone no longer signals completion
in watch clients or the host.
