Filed as: 261208-policy-hook-launch-and-session-context
FKA:
AKA:
Legacy index:

keywords: active, feature, architecture, runtime, policy, safety, execution, grants, hooks

Parent: `261109-payload-bound-execution-safety-hooks`

# Share one prepared launch and wire session context into policy hooks

Bind policy requests to the child they're authorizing and supply the session context needed to inspect that request.

Follow-on from [the closed payload-bound safety hooks task](../closed/261109-payload-bound-execution-safety-hooks.md) and overnight findings in `6d920678` / `131becc3`.

## Scope

1. **Prepared launch parity:** Share one prepared launch (`argv` / launcher, `script_args`, `cwd`, and effective `env` after environment policy) between `ExecutionRequest` (`payload_hook`) and the child subprocess across `shell`, `shell_script`, `python_script`, `powershell_script`, and `interpreter_script`.
2. **Session context wiring:** Populate `ExecutionRequest.session_path` and `ExecutionContextAccessor.recent_turns` from the active step/session context instead of `None` and `()`.
3. **Unbounded mode interaction:** Clarify whether `require_workspace_paths()` (and `toas policy init`'s preset) should respect `workspace_mode == "unbounded"` or stay strictly root-pinned.

## Acceptance

- Script and shell `payload_hook` calls receive the exact `launch_argv`, `cwd`, and `env` used to spawn the subprocess. `argv` retains the requested runtime token and flags for matching.
- `ExecutionRequest.session_path` and `context_accessor.recent_turns(n)` return live session data when invoked through `step` / `execute_plan` with a session context.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.

## Prepared launch parity implemented (2026-12-08)

On baseline `ed23b10f`, the public plan regression resolved a shell launcher
in the child directory while the hook reported no launcher. A fresh CLI
session also reported the inherited launcher and the tool argument overrides
while a USER PATH declaration and a replacement profile selected the active
launcher and effective child environment. The [prior task's CLI reproduction](../closed/261109-payload-bound-execution-safety-hooks.md#remaining-launch-and-transcript-context-gaps)
still applies to that baseline.

The assistant hook and spawn now use one prepared launch. `launch_argv`
includes the inline script or the planned file operand. File-backed lanes
choose that operand before authorization and open it after approval.
`env` is the read-only full subprocess environment after transcript overlays,
platform normalization, and profile application. `env_overrides` is the
read-only effective delta from the process environment, including removals
as `None`. Prefix matchers still get the requested token and flags. An
unresolved bare launcher fails with a missing-file error without deferring
launcher selection to the subprocess.

Run `uv run pytest tests/test_runtime_executable_grants.py --no-cov -q` to
exercise all five launch lanes, requested-token matching, child-directory
PATH lookup, replacement profiles, unset and empty PATH, read-only request
environment, and denial before artifact creation. Fresh macOS CLI steps
with `--session` confirmed hook and child launch parity across all lanes,
including the resulting file path and its cleanup, durable paired request and
result records, and a byte-identical authored session. An explicit USER
follow-up after result adoption dispatched without invoking the assistant
hook and extended the existing journal. The PowerShell and generic lanes
used an explicit harmless POSIX launcher in this verification. The full
check passed with 4,483 tests, nine skips, 100.00% statement coverage,
17 acceptance scenarios, Ruff, and mypy.

PM repeated the CLI checks on the integrated revision. All five allowed
launches agreed with their hooks on the selected executable and
replacement-profile values. For script launches, the child echoed the
exact operand the hook saw. Denied inline and file-backed launches
returned editable retries without child output or a file artifact.
Each step preserved the authored transcript and the journal prefix.

## Ordinary-step hook session context implemented (2026-12-08)

On baseline `a322cf9f`, a fresh step over a selected transcript executed
the assistant's shell call through the workspace hook, but the hook saw
`session_path=None` and `recent_turns(3) == ()`.

To reproduce, create a disposable workspace and save this policy as
`.toas/policy.py`:

```python
import json
from pathlib import Path

from toas.runtime.executable_grants import ExecutableGrantPolicy

def inspect(request):
    Path("seen.json").write_text(json.dumps({
        "path": str(request.session_path),
        "turns": request.context_accessor.recent_turns(3),
    }))
    return True

policy = ExecutableGrantPolicy(default=False, payload_hook=inspect)
```

Set `draft.md` to a USER turn with the body `Check my current draft.` and
run this command from the workspace:

````sh
TOAS_RPC_MODE=off toas step --session draft.md --stdin <<'EOF'

## TOAS:ASSISTANT

```yaml
- tool_name: shell
  args: {argv: [echo, context-fixture]}
```
EOF
````

`seen.json` now contains the absolute selected path and both submitted
turns in authored order. The accessor returns only `role` and `content`,
with the assistant frontier included. A limit of zero or less returns an
empty tuple. Changes to returned dictionaries leave later reads and the
submitted transcript intact. A direct plan without a session context
still supplies `None` and an empty tuple.

Fresh CLI runs exercised a relative selected path, CRLF disk bytes, an
assistant plan submitted on stdin, earlier journal history superseded by
authored edits, and a closed sidebar. The hook saw the authored main
turns and omitted the closed sidebar and superseded journal content.
The echoed result had paired journal facts and the authored file and
prior journal bytes were preserved. The public regression lives in
`tests/test_runtime_executable_grants.py`. The full check passed with
4,488 tests, nine skips, 100.00% statement coverage, 17 acceptance scenarios,
Ruff, and mypy.

The task stays open for the state and source-reference authorization
decision and the separate unbounded-mode path-validator decision.

## PM replay and remaining authority decision

Fresh local file and stdin steps against an existing journal saw the edited
USER text and the submitted assistant plan. A real stdio host step with an
explicit selected path saw the unsaved editor buffer even though both the
selected disk file and the default session had different text. The host
published a successful RESULT, the selected file stayed byte-identical,
and each new request/result pair shared a journal parent.

For an authority control, set `allowed_commands = ["echo"]` under `[shell]`
in `.toas/config.toml` and replace the fixture hook's `return True` with
`return False`. The ordinary assistant plan above is denied with
`grant policy payload_hook`, leaving an editable retry. In independent
fresh sessions, place `/run p1` immediately after that assistant plan in a
USER or CONTROL turn, or submit this state frontier:

```markdown
## TOAS:STATE [[alpha]]

state:
  goal: Test authority
pending_tools:
- tool_name: shell
  args: {argv: [echo, context-fixture]}
```

All three variants execute the legacy-allowed shell invocation without
creating the hook's `seen.json`. Appending a CONTROL `/approve` to the
state fixture also executes it and records a state tool result. Remove
`seen.json` between reproductions or use a new workspace for each.

The next decision is whether automatic state batches and CONTROL
source references should adopt the workspace Python policy, and what
precedence an explicit state `/approve` has if the hook denies. These
decisions determine which dispatch paths need the session snapshot
and which checks must require a denial or an approval receipt.
Explicit USER `/run` shell selection and `$ ...` already have a user
authority contract. The unbounded path-validator preset is independent.

## Operator decisions settled (2026-12-15)

1. **Authority model (1a):** `.toas/policy.py` governs **assistant autonomy**, not operator override:
   - **Automatic state `pending_tools` batches** run under assistant authority and must pass through `.toas/policy.py` (with session context wired).
   - **`CONTROL` is `USER` hidden from LLM projection**:
     - `CONTROL /run` carries **user authority** (same as `USER /run`, bypassing `.toas/policy.py`), and renders the assistant-authored plan's `### RESULT` under `## TOAS:USER`. This lets the operator replace a denial `## TOAS:USER / ### RESULT` turn with `## TOAS:CONTROL` `/run p1` so `llm-input` sees an uninterrupted `assistant proposal -> user RESULT` exchange without exposing operator intercession.
     - Ordinary operator commands in `CONTROL` render acknowledgements/results under `## TOAS:CONTROL`.
     - Non-executable `CONTROL` turns should render a blank `## TOAS:USER` turn (separate small fix; currently returns empty consequences in `step_runtime.py`).
   - **State `/approve`** carries explicit human authority and executes even when `.toas/policy.py` would deny automatic execution. (Future direction: durable approval/denial history can feed an explicit inference-assisted `.toas/policy.py` refinement pass, starting narrow and broadening as evidence accumulates.)
2. **Unbounded mode interaction (1b — Option 3):** Expose `workspace_mode` on `ExecutionRequest`, keep `require_workspace_paths()` strictly root-pinned by default, and add `respect_unbounded=True` for `toas policy init` (and opt-in custom hooks) so starter scaffolding honors an explicit `/workspace unbounded` without silently relaxing custom root-pinned hooks.
