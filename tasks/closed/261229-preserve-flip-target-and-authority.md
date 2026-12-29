Filed as: 261229-preserve-flip-target-and-authority
FKA:
AKA: preserve flip target and authority
Legacy index:

keywords: historical, implementation, surface, correctness, transcript, vim, policy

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

## Completion evidence

The parser now supplies the same main-turn source lines to the CLI, LSP,
outline and inspection. A cursor inside a channel, preamble or other
nonflippable region cannot select a different turn. Body replacement stops
before a trailing channel and refuses an interleaved channel or thinking
block. Existing no-cursor navigation remains available.

An isolated structured retry cycles through JSON, Python and YAML with its
authored heading and pending suffix intact. A repeated failure can reissue
the retry without its heading. Both the referenced tail and edited inert
tail survived another flip in that form. Ambiguous retries refuse conversion.
Automatic review keeps the selected authority through the final view. An
operator can still choose `run` or `bounded` explicitly.

Verified with fresh local CLI processes, Vim and stdio LSP. After the edited
read retry, the order file held `a` until the promoted tail was stepped, then
`ac`. The direct retry executed the narrow `bravo.p1.o3 --bounded` suffix
and produced `ab`. The original assistant stayed intact, the changed retry
branched from its aligned prefix, and journal prefixes and submitted bytes
were preserved. A channel cursor refused in Vim and offered no LSP edit.
Changing the adjoining plan preserved the side conversation verbatim.

After bounded diff and next, step refused `cwd=..` and produced no parent
file. Only an explicit `run` allowed the scratch write. The full macOS
`./scripts/check.sh` passed with 100% statement coverage, acceptance,
timing, Ruff, formatting, mypy, workboard and design metrics.

## Release Note

Flip a plan or a single editable retry under the cursor without changing
the pending work or adjacent channel. Cycling a `/run` reference keeps its
authority until you explicitly choose `run` or `bounded`.
