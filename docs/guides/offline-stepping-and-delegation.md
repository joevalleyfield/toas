# Bounded Offline Stepping and Skill Delegation

Sometimes you want TOAS to handle routine tool recovery on its own, stop cleanly when an assistant action crosses an authorization boundary, or hand a self-contained subtask to an isolated worker without pulling the full parent transcript into its context.

This walkthrough covers both workflows on small disposable repositories using fresh CLI processes (`toas step --offline`, `toas offline run|status|resume`, and `delegate_skill`) against a local `Qwen 4 A3B Q8_K_XL` server (`http://localhost:8081/v1` in these runs). Point `[llm]` at your own server and model; run IDs, block IDs, message IDs, timestamps, and model wording will vary per run.

---

## 1. Recover from tool failures with `toas step N --offline`

Create a small workspace with a Python module, a test, and native tool advertisement configured in `.toas/config.toml`:

```text
src/ledger.py
tests/test_ledger.py
.toas/config.toml
```

```toml
[llm]
base_url = "http://localhost:8081/v1"
model = "Qwen 4 A3B Q8_K_XL"
target = ""

[generation]
max_tokens = 1024

[runtime]
streaming_mode = "disabled"

[capability_advertisement]
profile = "core"
lane = "native"
native_tools = ["read_file", "find", "exec", "delegate_skill"]

[shell]
allowed_commands = ["uv", "ls", "cat", "mkdir"]
```

Initialize a dated transcript and adopt its bootstrap seed turn before writing your first task:

```bash
SESSION=$(toas new offline-demo)
toas step --session "$SESSION" >> "$SESSION"
```

Append a user turn that names `ledger.py` without its `src/` prefix so the first read hits a recoverable error:

```markdown
## TOAS:USER

Read `ledger.py` first (`read_file` on `ledger.py`). If that path is missing, locate the Python file with `find` and read it, then summarize what `net_total` does.
```

Step up to 8 turns locally with `--offline`:

```bash
toas step 8 --offline --session "$SESSION" > offline_step_out.md
```

Because `runtime.command_error_recovery` defaults to `"offline"` and turns remain in the 8-turn budget, TOAS feeds the Layer-2 `read_file` error back to the model instead of halting for manual retry staging. Here is the actual output emitted to `offline_step_out.md`:

````markdown
## TOAS:ASSISTANT [charlie Qwen 4 A3B Q8_K_XL 14:35:34 1.2s 993 tok m_a*r2n6te]

[READY] native tool calls: 1 request(s) staged for the next step.

```yaml
[
  {
    "tool_name": "read_file",
    "args": {
      "path": "ledger.py"
    }
  }
]
```

## TOAS:USER

### RESULT [charlie.p1.o1 ERROR read_file 14:35:34 1ms 400 tok]

[ERROR] read_file: tool read_file requires a file: /private/tmp/toas-offline-demo/ledger.py

## TOAS:ASSISTANT [delta Qwen 4 A3B Q8_K_XL 14:35:35 521ms 1.1k m_p*hqcp8k]

[READY] native tool calls: 1 request(s) staged for the next step.

```yaml
[
  {
    "tool_name": "find",
    "args": {
      "pattern": "*.py"
    }
  }
]
```

## TOAS:USER

### RESULT [delta.p1.o1 OK find 14:35:35 8ms 1.1k]

[OK] find: 2 matches
```text toas-output kind=result source=tool.find potency=inert
/private/tmp/toas-offline-demo/src/ledger.py
/private/tmp/toas-offline-demo/tests/test_ledger.py
```

## TOAS:ASSISTANT [echo Qwen 4 A3B Q8_K_XL 14:35:35 665ms 1.2k m_t*m52s75]

[READY] native tool calls: 1 request(s) staged for the next step.

```yaml
[
  {
    "tool_name": "read_file",
    "args": {
      "path": "/private/tmp/toas-offline-demo/src/ledger.py"
    }
  }
]
```

## TOAS:USER

### RESULT [echo.p1.o1 OK read_file 14:35:35 1ms 1.2k]

[OK] read_file: src/ledger.py
```python toas-output kind=file source=workspace potency=inert path=src/ledger.py block_id=ib_64d088cc1a99c955
def net_total(entries: list[int]) -> int:
    """Return the sum of ledger entries."""
    return sum(entries)
```

## TOAS:ASSISTANT [foxtrot Qwen 4 A3B Q8_K_XL 14:35:38 2.9s 1.4k m_m*yv30kn]

Here's a summary:

**`net_total`** takes a list of integers (`entries`) and returns their arithmetic sum. It's a thin wrapper around Python's built-in `sum()`, with a type annotation indicating it expects a list of `int` values and returns a single `int`.
...
````

Like ordinary `toas step`, `toas step N --offline` records every turn in `.toas/events.jsonl` and writes only the new turns to stdout without modifying `$SESSION`. Adopt `offline_step_out.md` into `$SESSION` before continuing there.

---

## 2. Pause on policy gates with `toas offline run` and resume from a fresh process

When you want TOAS to adopt new turns automatically and convert executable grant denials into durable pauses you can answer later from any shell, use `toas offline` instead of `toas step N --offline`.

Add a fail-closed `.toas/policy.py` that allows `ls` and `cat` while requiring operator approval for anything else:

```python
from toas.runtime.executable_grants import ExecutableGrantPolicy
from toas.runtime.matchers import allow_all

policy = ExecutableGrantPolicy(
    default=False,
    prefix_matchers={
        "ls": (allow_all(),),
        "cat": (allow_all(),),
    },
)
```

Adopt `offline_step_out.md` into `$SESSION` and append a turn that needs `mkdir`:

```markdown
## TOAS:USER

Use `exec` to run `mkdir reports`, then run `ls -d reports` and report the result.
```

Start the bounded offline runner and save any emitted block packet locally:

```bash
toas offline run --max-turns 6 --session "$SESSION" --sink .toas/block.json
```

When the model calls `exec` with `["mkdir", "reports"]`, `.toas/policy.py` denies it. `toas offline run` adopts the prefix turns into `$SESSION`, records the block in `.toas/events.jsonl`, writes the JSON packet to stdout and `.toas/block.json`, and exits with code **2**:

```json
{
  "block_id": "8b0f24d3497045b094b848501e109612",
  "block_kind": "permission",
  "context": [],
  "decision": {
    "command_decision_id": "8b0f24d3497045b094b848501e109612",
    "error": "tool exec disallows runtime: mkdir reports (grant policy default)",
    "grant_denial": {
      "argv": [
        "mkdir",
        "reports"
      ],
      "matcher_index": null,
      "operation_index": 0,
      "plan_index": 0,
      "prefix": "mkdir",
      "source": "default",
      "tool_name": "exec"
    },
    "launch": {
      "cwd": "/private/tmp/toas-offline-demo",
      "environment": {
        "bindings": [],
        "mode": "inherit",
        "profiles": [],
        "session_keys": [],
        "set": [
          "TOAS_EVENTS_PATH",
          "TOAS_SESSION_PATH"
        ],
        "unset": []
      },
      "executable": "/bin/mkdir",
      "operation": {
        "args": {
          "argv": [
            "mkdir",
            "reports"
          ],
          "cwd": "/private/tmp/toas-offline-demo"
        },
        "tool_name": "exec"
      }
    }
  },
  "head_id": "m_sb4mdpzsay66wdbdbaz0aa2wf5genxd2p2vzbvahc50xkp150xn0",
  "response_shape": "allow_deny",
  "resume_hint": "toas offline resume 8b0f24d3497045b094b848501e109612 --reply <allow|deny>",
  "run_id": "offline_b395dfd18162",
  "session_path": "/private/tmp/toas-offline-demo/.toas/session-261220-0935-offline-demo.md",
  "state": "pending",
  "summary": "Permission gate blocked `mkdir reports` (default)"
}
```

Review `decision.launch` before replying. Here the child inherits its
environment, with only the TOAS session and journal paths added. Active
profiles, matched executable bindings, session keys and effective changes
appear by name. The review hides environment values and omits the raw
transcript tail. Check the exact operation, executable and directory.

From a fresh shell, inspect pending blocks and deliver your decision:

```bash
toas offline status
toas offline resume 8b0f24d3497045b094b848501e109612 --reply allow --max-turns 6
```

`resume` exits `0` and prints:

```text
offline_b395dfd18162: quiescent (4 turn(s))
```

Inside `$SESSION`, TOAS recorded the one-shot approval, executed `mkdir reports` once without relaxing `.toas/policy.py`, let the model run the allowed `ls -d reports`, and adopted the final answer:

````markdown
## TOAS:USER

### RESULT [hotel.p1.o1 BLOCKED exec 14:35:57 1ms 1.5k]

[BLOCKED] exec: tool exec disallows runtime: mkdir reports (grant policy default)

## TOAS:USER

Operator decision for request 8b0f24d3497045b094b848501e109612: allow.
/decision allow 8b0f24d3497045b094b848501e109612

## TOAS:USER

### RESULT [india.p1.o1 OK exec 14:36:02 5ms 1.6k]

[OK] exec: exit=0

## TOAS:ASSISTANT [juliet Qwen 4 A3B Q8_K_XL 14:36:03 1.2s 1.7k m_ej*bnc38]

[READY] native tool calls: 1 request(s) staged for the next step.
...
````

`toas offline status` now reports `no pending blocks`, `reports/` exists on disk, and `.toas/events.jsonl` holds the append-only control trail:

- `block` (`8b0f24d3497045b094b848501e109612`, `run_id: offline_b395dfd18162`)
- `run` (`status: "blocked"`)
- `block_resolution` (`answer: "allow"`)
- `run` (`status: "running"`)
- `command_request` / `command_result` (`/decision allow 8b0f24d3497045b094b848501e109612`, `ok: true`)
- `run` (`status: "succeeded"`, `detail: "quiescent"`)

### Expiry, edits, and denying a block

If you pass `--expire-after <seconds>` when starting `toas offline run` and the window elapses, `toas offline status` marks `"state": "expired"` and appends `--force` to `resume_hint`. Resuming without `--force` fails closed:

```text
offline block 4a52403df67347bda9bf5e56d4516de2 has expired; pass --force to resume anyway
```

Passing `--reply deny --force` appends `Operator decision for request ...: deny. Stop the current plan.`, leaves the blocked action unexecuted, and lets the model stop cleanly (`quiescent`). Editing the paused transcript while a block is pending triggers the same `--force` guard.

`--force` lets you resume an expired or edited pause. The launch must still
match the approved request. If you edited the blocked assistant turn or
changed the environment, an allow reply is consumed and the command is
refused before execution. Append the intended assistant operation to
`$SESSION` and run `toas offline run` again. Inspect the new packet and reply
using its new block ID.

---

## 3. Delegate bounded tasks with `delegate_skill`

When a task benefits from a fresh, minimal context window—for example auditing a module or applying a scoped edit in a separate worktree—use `delegate_skill` from a callable turn (or let the assistant invoke it when advertised).

Set up a `jj` repository with a project skill at `.agents/skills/doc-audit/SKILL.md`:

```markdown
---
name: doc-audit
description: Audit Python functions for missing docstrings and optionally add them.
allowed_tools: [read_file, search, replace_block, write_file, exec]
max_turns: 6
max_tokens: 800
---

Inspect the target Python module(s) for public functions missing docstrings.
- In read-only mode, report which functions lack docstrings and suggest concise docstrings.
- When `write_enabled` is granted with `replace_block` or `write_file`, add the missing one-line docstrings and summarize the edit.
```

Suppose `src/ledger.py` has a documented `net_total` and an undocumented `positive_entries`, and `tests/test_ledger.py` runs with `python3 -m unittest discover -s tests` (with `[shell] allowed_commands = ["python3", "ls", "cat"]` in `.toas/config.toml`).

### 3a. Default read-only delegation

By default `write_enabled` is `false`, so the worker is capped to read-only tools even when the skill lists write tools in frontmatter. Step an ordinary `## TOAS:USER` plan in `.toas/session.md`:

````markdown
## TOAS:USER

Run a read-only audit on `src/ledger.py` first.

```yaml
operation: delegate_skill
arguments:
  name: doc-audit
  task: "Audit src/ledger.py for functions missing docstrings."
  inputs:
    scope: public-functions
  context_files:
    - path: src/ledger.py
      start_line: 1
      end_line: 20
  allowed_tools: [read_file, search]
  max_turns: 3
```
````

Running `toas step` produces one `RESULT` block containing the structured handoff, the stripped write tools in `diagnostics`, and the worker's `.toas/delegations/<run_id>.jsonl` trace path:

````markdown
## TOAS:USER

### RESULT [alpha.p1.o1 OK delegate_skill 14:37:01 18.2s 451 tok]

[OK] delegate_skill: doc-audit [completed]: Audited src/ledger.py in read-only mode. 2 public functions found: net_total (line 1) is documented; positive_entries (line 7) lacks a docstring. Proposed a concise one-line docstring matching the module's existing style. No files modified since write_enabled was not granted.
```text toas-output kind=result source=tool.delegate_skill potency=inert
run_id: dsw_d4305feb0a0c
skill: doc-audit
status: completed
turns_used: 2
allowed_tools:
- read_file
- search
summary: 'Audited src/ledger.py in read-only mode. 2 public functions found: net_total
  (line 1) is documented; positive_entries (line 7) lacks a docstring. Proposed a
  concise one-line docstring matching the module''s existing style. No files modified
  since write_enabled was not granted.'
outputs:
  audited_files:
  - src/ledger.py
  scope: public-functions
  coverage: 1/2 (50%)
  ...
  artifacts: []
diagnostics:
- stripped disallowed tool 'replace_block'
- stripped disallowed tool 'write_file'
- stripped disallowed tool 'exec'
max_tokens: 800
trace_path: .toas/delegations/dsw_d4305feb0a0c.jsonl
```
````

### 3b. Write-enabled delegation in an isolated `jj` workspace

To let the worker edit and run tests without touching your working copy, create an isolated `jj` workspace first and authorize it in the parent session via `## TOAS:CONTROL`:

```bash
jj workspace add -r @- --name audit-worker ../toas-delegation-worker
```

```markdown
## TOAS:CONTROL

/workspace add ../toas-delegation-worker
```

Step the control turn (`toas step >> .toas/session.md`), then step a `write_enabled: true` delegation targeting that workspace with explicit `allowed_tools` and `context_files`:

````markdown
## TOAS:USER

Apply the docstring edit in the isolated workspace and verify the tests pass.

```yaml
operation: delegate_skill
arguments:
  name: doc-audit
  task: "Add the missing docstring to positive_entries in src/ledger.py, then run python3 -m unittest discover -s tests."
  context_files:
    - src/ledger.py
  write_enabled: true
  allowed_tools: [read_file, replace_block, exec]
  workspace: ../toas-delegation-worker
  max_turns: 5
```
````

`toas step` returns the worker's execution workspace, touched paths, structured outputs, and trace:

````markdown
## TOAS:USER

### RESULT [alpha.p1.o1 OK delegate_skill 14:40:38 8.5s 376 tok]

[OK] delegate_skill: doc-audit [completed]: Added a one-line docstring to positive_entries in src/ledger.py and ran the test suite; 2 tests passed.
```text toas-output kind=result source=tool.delegate_skill potency=inert
run_id: dsw_fabe4d3c3533
skill: doc-audit
status: completed
turns_used: 4
allowed_tools:
- exec
- read_file
- replace_block
summary: Added a one-line docstring to positive_entries in src/ledger.py and ran the
  test suite; 2 tests passed.
outputs:
  artifacts:
  - src/ledger.py
  docstring_added: positive_entries -> "Return the entries that are greater than zero."
  test_command: python3 -m unittest discover -s tests
  test_result: OK (2 tests, exit 0)
diagnostics: []
max_tokens: 800
workspace: /private/tmp/toas-delegation-worker
artifacts:
- src/ledger.py
trace_path: .toas/delegations/dsw_fabe4d3c3533.jsonl
```
````

Review the worker's changes and trace before integrating:

- Your parent `src/ledger.py` is unchanged, while `jj -R ../toas-delegation-worker diff --git` shows the added docstring:

  ```diff
   def positive_entries(entries: list[int]) -> list[int]:
  +    """Return the entries that are greater than zero."""
       return [value for value in entries if value > 0]
  ```

- Parent `.toas/events.jsonl` holds only `workspace_scope`, `tool_request`, and `tool_result`—no worker prompts or turns leak into parent history.
- `.toas/delegations/dsw_fabe4d3c3533.jsonl` holds the append-only worker `start`, `turn`, and `handoff` records (`read_file` -> `replace_block` -> `exec` -> JSON handoff).

Note two guardrails when sizing delegated runs:

- `max_turns` and `max_tokens` in `SKILL.md` frontmatter act as upper bounds alongside the parent settings, so a call cannot escalate past them (`min(...)` narrowing). Passing `context_files` keeps the worker from spending extra turns locating files.
- Worker `exec` calls still obey parent `shell.allowed_commands` and `.toas/policy.py`, and TOAS CLI invocation and nested `delegate_skill` calls are blocked.

---

## Where to go next

- [docs/capabilities.md#offline-block-and-resume](../capabilities.md#offline-block-and-resume) — full `toas offline` flags, `--notify-cmd`, and `delegate_skill` runtime contracts.
- [docs/executable-policy.md](../executable-policy.md) — writing `.toas/policy.py` matchers and payload hooks.
- [docs/guides/working-in-the-transcript.md](working-in-the-transcript.md) — everyday transcript moves (`xtrace`, in-place repair, capability walls, closed channels, and `llm-input`).
- [docs/guides/continuing-long-running-work.md](continuing-long-running-work.md) — compacting long sessions and restoring work in a successor transcript.
