Filed as: 261109-payload-bound-execution-safety-hooks
FKA:
AKA: payload safety hooks; whole-script safety evaluation; runtime payload evaluation; execution safety callable; grant policy convergence; callable safety hook
Legacy index:

keywords: active, feature, architecture, runtime, policy, safety, execution, grants, contract

Parent: `260803-language-exec-fenced-block-lane`
Related: `260830-exec-grant-policy-matchers`; `261102-executable-policy-module-and-validators`; `260530-shell-lane-spawn-semantics`

# Payload-Bound Execution Safety Hooks and Grant Policy Convergence

## Intent

Unify assistant execution authorization around a first-class payload safety hook capable of inspecting full runtime-bound command and script bodies, eliminating the blind spots of prefix-only token matching and subsuming the fragmented legacy grant system.

## Context & Motivation

TOAS currently enforces assistant execution boundaries through two disconnected mechanisms:
1. **Legacy string grants** (`shell.allowed_commands` / `SHELL_ALLOWED`): parsed via `shell_grants.py` into exact, prefix, or glob matchers.
2. **Post-resolution executable policy** (`ExecutableGrantPolicy` in `.toas/policy.py`): tri-state matchers dispatched by `argv[0]`.

This structure introduces three distinct design and operational friction points:

* **Prefix and token dispatch blind spot**:
  `ExecutableGrantPolicy` is strictly keyed on `prefix = argv[0]`. When evaluating scripted tools (`shell_script`, `python_script`, `powershell_script`, `interpreter_script`), TOAS only passes isolated segment command leaders (`['echo']`, `['git']`) or the launcher binary path (`['/bin/sh']`, `[sys.executable]`). The actual runtime-bound script body is never presented to any policy hook or validator. A policy cannot inspect the script for dangerous patterns, perform AST validation on Python code, or submit the payload to a safety model.

* **Grammar mismatch and false-positive blocks**:
  `ShellScriptCommandSegmenter` attempts to extract command names from arbitrary shell text, but its control/syntax vocabulary is limited to `if, then, elif, else, fi, while, until, do, done`. Common POSIX grouping syntax like `{ ... }` or subshells `( ... )` are misidentified as executable binary names. Because the grant grammar only accepts alphanumeric identifiers (`[A-Za-z0-9._+-]+`), the policy engine disallows `{` with an error indicating an override is needed, yet the grant language possesses no syntax capable of expressing permission for `{`.

* **Fragmented authority and legacy duality**:
  Although `docs/executable-policy.md` specifies that legacy grants are a fallback when no policy module exists, `src/toas/tools.py` continues to evaluate `validate_shell_script_args` and `validate_shell_args` against the legacy allowlist *before* reaching `_authorize_resolved_runtime`. As a result, programmatic policies cannot act as a true middle ground without operators first neutralizing the legacy gate via `glob:*`.

A unified **payload safety hook** resolves these issues by elevating authorization from isolated first-token checks to comprehensive payload inspection. The existing prefix matchers and legacy grants can be cleanly expressed as built-in validators within this hook, providing a smooth path toward deprecating legacy string grants entirely.

## In Scope

- [x] **Payload Safety Seam**: Define an execution safety evaluation contract in `src/toas/runtime/` that accepts the full runtime-bound payload:
  ```python
  evaluate_payload_safety(tool_name: str, payload: str | Sequence[str], context: ExecutionContext) -> ExecutableGrantDecision
  ```
  with tri-state semantics (`allow`, `deny`, `abstain` / `default`).
- [x] **Script Body Inspection**: Wire `shell_script`, `python_script`, `powershell_script`, and `interpreter_script` in `src/toas/tools.py` so their entire script body is passed to the safety evaluator prior to subprocess launching.
- [x] **Full Command Line Inspection**: Wire `shell` calls so both the structured `argv` and the resolved command line are available to safety hooks.
- [x] **Policy Module Integration**: Extend `.toas/policy.py` discovery (`src/toas/runtime/policy_loader.py`) to support payload evaluators / global safety callables alongside or superseding prefix matchers (e.g. `safety_evaluator` or `payload_matchers`).
- [x] **Grammar & Syntax Normalization**: Update `ShellScriptCommandSegmenter` in `src/toas/shell_grants.py` to handle POSIX compound grouping (`{`, `}`, `(`, `)`) as syntax rather than command candidates, eliminating false-positive command blocking.
- [x] **Legacy Seam Convergence**: Resolve the dual-gate sequencing in `src/toas/tools.py` so that an active executable policy / payload hook supersedes the legacy string allowlist rather than being trapped behind it. Implement a legacy grant validator that runs legacy string grants as a standard payload validator for backwards compatibility.
- [x] **Standard Payload Validators**: Provide built-in payload safety primitives in `src/toas/runtime/matchers.py` (e.g. `deny_script_pattern`, `ast_validate_python`, `require_workspace_paths`).
- [x] **Unit & Acceptance Coverage**: Add comprehensive tests covering payload evaluation across all script and shell tools while maintaining 100.00% statement coverage under `./scripts/check.sh`.

## Out of Scope

- Modifying user authority bypass: explicit user `$ ...` intent at the frontier remains unbounded and operator-authorized.
- In-process sandboxing of Python interpreters: subprocess isolation and policy gates remain the enforcement boundary.
- Dynamic transcript modification of Python safety callables mid-session.

## Acceptance Criteria

1. A policy module (`.toas/policy.py`) can export a payload safety callable that receives the complete script body for `shell_script`, `python_script`, etc., and can allow, deny, or abstain based on whole-payload analysis.
2. Shell script compound commands (e.g. `{ cmd1; cmd2; }`) are recognized as shell grouping syntax and no longer trigger false-positive `disallows command: {` errors.
3. When an executable policy or payload safety hook is active, it serves as the authoritative execution gate without requiring operators to configure `glob:*` on legacy string allowlists.
4. Legacy string grants remain fully supported as a fallback or standard validator for workspaces without an explicit policy module.
5. All tests pass with 100.00% statement coverage under `./scripts/check.sh`.

## Authorization spike (2026-11-13)

| Lane | Current gate and launch input |
| --- | --- |
| Assistant `shell` | Workspace policy sees normalized argv, then the legacy grant checks the executable token. Both must allow. Cwd, timeout, and environment validation remain in `tools_cluster/shell_ops.py`. |
| Assistant `shell_script` | Legacy checks the parsed segment leaders first. Workspace policy checks each leader and, for an explicit or configured runtime, the launcher argv without the script operand. The system-default launcher is outside that launcher check. |
| Assistant `python_script` / `powershell_script` | Workspace policy checks the explicit, configured, or default launcher. The tool validates and writes the script body to an artifact in its cluster runner after that check. |
| Assistant `interpreter_script` | Workspace policy checks the required explicit launcher. The cluster runner validates and writes the body to an artifact. |
| Direct user shell | `step._execute_user_shell` dispatches to the user branch of `execute_shell_call`, outside both assistant grants. User-owned YAML shell operations also use a separate user-context path. |

The step runtime loads the module in `runtime/step_runtime.py` and threads its
decision policy into the tools facade for assistant execution. Missing module
returns `None`, leaving the legacy gates active for shell and shell scripts.
The module and the effective transcript/config string grants are resolved
independently. The existing shell order is module then legacy, while the
shell-script order is legacy then module. Descriptions above of legacy checks
preceding workspace policy apply to script segments only.

The prefix selector evaluates the requested launcher token. The common process
runner later applies environment policy and resolves a bare executable against
PATH, so the token is not necessarily the filesystem executable ultimately
passed to subprocess. Preserve prefix matching semantics when introducing an
actual resolved launcher field. Queue execution in
`runtime/operator_command_replay.py` also has a direct plan call without a
workspace policy argument. Source-reference authority and queue adoption
require a separate decision; the payload hook must follow the chosen authority
at each entry point.

This slice removes the shell facade's second argv conversion. Workspace
matchers now receive the same normalized arguments that proceed to the legacy
gate and subprocess, including lowercase YAML boolean scalars and empty
positional strings. The public plan regression checks that the matcher and
runner see the same vector. Both existing gates still apply.

### Follow-on implementation order

1. Specify the authority table before changing gates. Decide whether an
   explicit payload decision ends evaluation, what an abstention falls
   through to, and whether transcript grants have an effect under a module.
   Define which queue and source-reference paths execute as assistant.
   Cover combinations of explicit allow, deny and abstain, legacy allow and
   deny, module absence, and direct user authority through public entry points.
2. Bind the normalized payload once per assistant execution. Give shell
   evaluators normalized argv and the resolved executable. Give script
   evaluators the actual body and launcher ahead of artifact creation or
   spawn. Assert on denied calls that no subprocess starts and no script
   artifact is written.
3. Separate POSIX grouping recognition from authorization convergence. Add
   public shell-script tests for grouping around allowed commands and for
   grouping around denied commands. Exercise grouping tokens without changing
   policy authority.

### Proposed authority decision table (2026-11-13; not implemented)

| Authority / module | Payload decision | Executable policy | Legacy grant | Proposed result |
| --- | --- | --- | --- | --- |
| Direct user shell | any | any | any | Execute under user authority; assistant policy does not apply. |
| Assistant, no module | unavailable | unavailable | allow / deny | Apply existing legacy behavior; other validation still applies. |
| Assistant, module | allow | any | any | Allow authorization; ordinary input, workspace and process validation still applies. |
| Assistant, module | deny | any | any | Deny before artifact creation or spawn. |
| Assistant, module | abstain / absent | allow / deny | any | Apply module executable matcher or its default. |
| Assistant, module | error / invalid result | any | any | Fail closed; surface the policy error. |

This selects a single authoritative module, with terminal explicit payload
answers. An operator may deliberately compose legacy grants into a module,
provided the future validator makes that composition explicit. In particular,
transcript grant and revoke mutations affect the legacy grant set; under a
module they would have no effect unless the module explicitly consults that
set. An operator relying on an immediate transcript revoke must not assume it
constrains a module that does not opt in. Direct user shell remains separately
authorized and is unaffected by either mechanism.

This is a proposed breaking change from today's intersection of gates, not a
safe silent upgrade: a module allow or permissive default may allow calls that
legacy grants currently block, while a module default deny may block calls a
transcript grant formerly enabled. Require an explicit configuration choice or
migration opt-in before switching existing installations; retain current
behavior until then and make the selected authority and transcript-grant effect
visible to operators. A deny-only payload filter combined with the existing
intersection would preserve legacy restrictions, but would not let a module
express an independent allow, and perpetuates the `glob:*` workaround. A
module-first policy with automatic legacy fallback on abstention preserves some
old grants but makes module defaults and transcript revocations unexpectedly
change authority; explicit composition is easier to audit. Decide the exact
configuration and diagnostics with the implementation, not by silently
changing the gate here.

The payload must be the exact normalized execution input, with requested and
resolved launcher identities distinguished; prefix matching keeps its current
requested-token semantics. Bind it before script artifact creation, preserve
normal validation, and test denial has neither artifacts nor subprocesses.
Queue replay and source-reference paths need explicit authority classification
before they can use this table. Grouping recognition needs quote-aware parsing:
blindly treating shlex's unquoted output as syntax can confuse a quoted command
name with shell punctuation and weaken the legacy gate.

This slice rejects non-boolean executable policy defaults, including truthy
strings such as `"false"`, rather than coercing them to allow. No authorization
precedence or transcript grant behavior is changed.

## Settled decider interface and migration contract (2026-12-07)

- **Typed request (`ExecutionRequest`):**
  - Required (no defaults, forcing every runtime call site to wire them):
    `tool_name`, `argv`, `cwd`, `env_overrides`, `workspace_roots`,
    `context_accessor` (read-only `read_file` bounded to `workspace_roots` and
    `recent_turns`), and `intent` (active user prompt, `STATE` goal, or
    tool-call intent).
  - Explicitly `| None = None` when N/A for a tool or stateless caller:
    `script`, `stdin`, `resolved_executable`, `runtime_source`, `session_path`.
- **Policy evaluation order on `ExecutableGrantPolicy`:**
  `payload_hook(request)` -> `prefix_matchers(argv)` -> `default` (tri-state
  `True` / `False` / `None` abstain).
- **Migration path:** pre-cutover `.toas/policy.py` base/merge helpers and an
  explicit `legacy_shell_grants()` matcher before cutting over authority so
  workspaces can migrate off the temporary `glob:*` bridge cleanly.

### Slice 1 (2026-12-07)

Implemented `ExecutionRequest`, `ExecutionContextAccessor`,
`ExecutableGrantPolicy.evaluate_request` / `merge`, `legacy_shell_grants()`,
`base_read_only_policy()`, and `tools.py` wiring across `shell`,
`shell_script`, `python_script`, `powershell_script`, and `interpreter_script`.
Authority remains unchanged (intersection with legacy grants) until Slice 2.

### Slice 2 (2026-12-08)

- Direct authority cutover in `tools.py` / `shell_ops.py`: active
  `ExecutableGrantPolicy` supersedes legacy `shell.allowed_commands` without
  requiring `glob:*`.
- `policy_loader.py`: supports `payload_hook` / `PAYLOAD_HOOK` standalone or
  alongside `prefix_matchers`.
- `matchers.py`: added `deny_script_pattern`, `ast_validate_python`, and
  `require_workspace_paths`.
- `shell_grants.py`: quote-aware POSIX grouping (`{`, `}`, `(`, `)`) in
  `ShellScriptCommandSegmenter`.
- `cli_policy_commands.py`: added `toas policy init` to preseed `.toas/policy.py`
  with `base_read_only_policy()`, `require_workspace_paths()`,
  `ast_validate_python()`, and `legacy_shell_grants()`.

### Shell script hook return validation (2026-12-08)

At baseline `b84f9f6f`, a shell-script payload hook returning a string
fell through to the segment policy. With that policy and the legacy grant
allowing the command, `toas step` ran it and recorded a successful
`tool_result`. The shell-script runner now shares the request evaluator's
hook return validation. Explicit allow, explicit deny, and abstention keep
their existing behavior, including the legacy gate and segment checks.

To reproduce in a fresh workspace, set `[shell]` and
`allowed_commands = ["touch"]` in `.toas/config.toml`. Use this
`.toas/policy.py`:

```python
from toas.runtime.executable_grants import ExecutableGrantPolicy

policy = ExecutableGrantPolicy(
    default=True,
    payload_hook=lambda _request: "invalid",
)
```

Set `.toas/session.md` to the following and run
`TOAS_RPC_MODE=off toas step`:

~~~markdown
## TOAS:ASSISTANT

```yaml
- tool_name: shell_script
  args:
    script: touch unexpected-marker
```
~~~

The fixed CLI printed `executable grant payload_hook must return bool or
None` and an editable retry. The workspace marker stayed absent and the
authored transcript stayed byte-identical. The journal recorded a request
and a failed result related to the assistant message. A fresh control
returning `True` printed success and created the marker. The public plan
regression additionally asserts the missing side effect on invalid return.

Independent CLI controls used a fresh assistant-authored `echo` script for
each decision. Allow and abstain produced successful results. Deny and
invalid return produced failed results without command stdout. Each
request/result pair pointed to the authored assistant turn, and all four
transcript files stayed byte-identical.

## Context accessor bounds and launch fidelity (2026-12-08)

At baseline `300171e8`, a policy hook could read outside its request roots
through `context_accessor.read_file` in unbounded tool mode. The accessor
now resolves paths against the request's captured base and roots. Reads
through `..`, absolute paths, or symlinks are refused when the resolved
path is outside every root. Relative reads into another admitted root still
work, and the accessor retains those same bounds after the plan returns.

To reproduce, create an `outside.txt` fixture immediately above a fresh
workspace, an `inside.txt` fixture within it, and an `outside-link.txt`
symlink in it pointing to the outside fixture. Set `[shell]` and
`allowed_commands = ["echo"]` in `.toas/config.toml`. Install the following
`.toas/policy.py`:

```python
from pathlib import Path
from toas.runtime.executable_grants import ExecutableGrantPolicy

def inspect(request):
    read_file = request.context_accessor.read_file
    outcomes = [read_file("inside.txt")]
    for name in ("../outside.txt", "outside-link.txt"):
        try:
            outcomes.append(read_file(name))
        except RuntimeError as exc:
            outcomes.append(str(exc))
    Path("seen.txt").write_text(repr(outcomes))
    return True

policy = ExecutableGrantPolicy(default=True, payload_hook=inspect)
```

Start with a USER turn containing `/workspace mode unbounded`, then run
`TOAS_RPC_MODE=off toas step`. Append the emitted mode confirmation and
an ASSISTANT turn with the following callable fence. Step again in a new
process.

```yaml
- tool_name: shell_script
  args:
    script: echo fixture
```

The baseline hook reads all three paths. The fixed hook reads the inner
fixture and gets `tool disallows path outside workspace` twice. The
second step prints a successful shell-script result with `fixture`.
The authored transcript stays byte-identical across that step. The
journal retains its previous bytes and appends one request/result pair
related to the assistant turn without inference. Fresh runs also checked
that an explicit policy denial returns a failed result without launch
stdout.

The public plan regression reproduced the accessor failure at baseline
and passed with the fix. The full check passed with 4,469 tests, nine
skips, 100.00% statement coverage, 17 acceptance scenarios, Ruff and mypy.
The local verification log is `/private/tmp/toas-context-eng-check-final.log`.

### Remaining launch and transcript-context gaps

A fresh CLI step with an assistant script saw a different launcher in
the hook than actually ran. To reproduce, create executable
`parent-bin/cycle-probe` and `active-bin/cycle-probe` scripts, each with
`#!/bin/sh` followed by a `printf` of its directory label and
`"${CYCLE_PROBE_TAG-unset}"` and `"${CYCLE_PROBE_DROP-unset}"`. Start the
CLI with the absolute parent bin prepended to the inherited PATH and
`CYCLE_PROBE_DROP=host`. In a preceding USER turn, use `/env set PATH
<absolute-active-bin>`, `/env set CYCLE_PROBE_TAG transcript`, and
`/env unset CYCLE_PROBE_DROP` on separate lines. In the assistant fence,
set `runtime: [cycle-probe]` and an `env` map with `PATH` set to the
absolute parent bin and `CYCLE_PROBE_TAG: arg`. Use `script: echo fixture`
with `shell_script` or `script: print('fixture')` with `python_script`.
Extend the hook to record `resolved_executable`, `env_overrides`,
`session_path`, and `context_accessor.recent_turns(3)`.

Both script hooks reported the parent launcher and argument values,
while both processes printed the active label, `transcript`, and
`unset`. The plain shell control reported the active launcher but still
omitted the transcript unset from `env_overrides`. An exact
`shell.environment.bindings` selector for the active executable, bound
in `replace` mode to a profile setting `CYCLE_PROBE_TAG = "profile"`,
made all three child processes print `profile` while the hook still
reported the pre-profile value. With an explicitly selected
`toas step --session <path>`, all hooks reported `session_path` as
`None` and recent turns as empty despite the authored USER turn.

Next, prepare one invocation from lane-specific validated inputs,
effective process environment and child working directory. Reuse its
resolved launcher for both policy and actual launch, before script
artifact creation. Keep the requested token for prefix matchers. Verify
relative and empty PATH entries, transcript set/unset, environment
profile replacement, and script lanes that do not accept an argument
environment. Then wire recent turns to the submitted transcript and
session path to the actual selected session, with explicit stateless
behavior and coverage of state and source-reference dispatch. The policy
authority cutover follows those checks.

The PM independently repeated the two-step accessor fixture and the absolute
USER PATH overlay on the primary line. Both script lanes ran the launcher
from the transcript PATH while reporting the executable from the inherited
PATH. The selected transcript stayed byte-identical, and each operation's
request and result shared its assistant turn. The
[executable policy guide](../../docs/executable-policy.md) now describes the
current request fields and the legacy shell gate.

The integrated macOS `scripts/check.sh` passed with 4,469 tests, nine
skips, 100.00% statement coverage, 17 acceptance scenarios, Ruff, and mypy.
