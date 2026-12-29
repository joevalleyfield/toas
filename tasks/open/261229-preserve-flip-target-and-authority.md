Filed as: 261229-preserve-flip-target-and-authority
FKA:
AKA: preserve flip target and authority
Legacy index:

keywords: active, implementation, surface, correctness, transcript, vim, policy

Related: `261228-named-turn-run-stage-and-view-cycling`

# Preserve flip target and authority

## Intent

Let operators review a selected plan or retry in another view without changing the turn they are editing, widening its authority or repeating already completed work.

## Verified on 1c5126c7

Use a disposable workspace with this `.toas/session.md` and local execution
(`TOAS_RPC_MODE=off`). Keep the assistant and both plan fences intact.

~~~markdown
## TOAS:USER

Test

## TOAS:ASSISTANT [bravo]

```json exec
[{"tool_name":"shell_script","args":{"script":"printf a >> order"}},{"tool_name":"read_file","args":{"path":"missing.txt"}},{"tool_name":"shell_script","args":{"script":"printf b >> order"}}]
```

```bash exec
printf X >> order
```

## TOAS:USER

/run bravo.p1 --bounded
~~~

Use `toas flip-view yaml --json` and replace the last turn body with its
`content`. Change only that body’s `printf b` to `printf c`. Run `toas step`,
append its output, create note.txt and change only the active retry path to
note.txt. Use `toas flip-view json --line N --json` with N on that path or
the pending tail. The CLI returns turn 2, the original assistant, with X
included. Vim `:ToasFlipView json` also rewrites the assistant. Applying the
CLI replacement and stepping again wrote `aa` instead of continuing the read.
The same wrong target occurs on a direct reference retry. With the edited
retry alone the read succeeds and promotes the bounded c tail for one step.

In a second disposable workspace add `"cwd":".."` to the first script’s args
and use the original bounded reference. Direct step rejects the outside cwd.
Instead apply `toas flip-view diff` then `toas flip-view next` to that user
body. The returned command drops --bounded and step writes a in the parent.
See [named turns](../../docs/capabilities.md).

## Acceptance

- Explicit cursor actions act on the chosen turn or report why it cannot
  flip. Review the active retry without changing its pending work or any
  other turn. Verify the next fresh steps execute only the selected suffix
  once, with correct results and append-only journal. Keep existing
  no-cursor navigation and deliberate assistant/disallow actions usable.
- A review cycle preserves the explicit authority and selection, including
  through edits, snap-back and retries. Deliberate authority changes stay
  available. Verify bounded refusal after cycling and explicit direct
  execution in scratch. Exercise CLI, Vim and LSP and document the workflow.
