# Handoff And Harness Friction

Status: observation note; knowledge artifact, no task required.

Filed from the session that implemented `generation.effort`
([tasks/open/261209-model-effort-configuration.md](../../tasks/open/261209-model-effort-configuration.md)).
That work shipped green, but took roughly forty-five turns for a change whose
mechanical core is nine files. This note separates the friction that was
mine from the friction that came from the loop, because the second kind is
fixable and the first kind is only fixable by noticing it.

## Unverified commands in a handoff

The session opened from a compaction handoff whose "Commands to Run" section
listed `uv run pytest tests/test_config_parsing.py -q`. No such file exists;
config tests live in `tests/test_config.py`.

The framing matters more than the miss. That command was not invented by a
predecessor in some other role or by the harness mechanically. It was written
by the same model, at the same position in the loop, one compaction earlier.
"It wasn't my fault" was the wrong first instinct and it obscured the actual
lesson: a handoff that emits unverified commands hands the successor a false
premise with no signal distinguishing it from verified context.

A handoff should list only commands observed executing during the session,
or label the section explicitly as unverified. The failure is quiet by
construction — a wrong path in a command list reads exactly like a right one
until it exits 4.

The operator's own hint arrived as a bare `find . -name "test_config*"` at the
end of the session. That is the correction the loop should have made cheap at
the front rather than expensive at the back.

## Findings must cite an observed run

The session that shipped effort recorded a finding nobody had observed. The
task file claimed `/config show generation` was a dead pointer, assembled
from two static texts: a `next_action` entry in `assets/help/config.yaml`
and the string `"no matching keys for {filter_text!r}"` in the show
handler. The finding was the conjunction of the two. It was never a run.

Verification took four queries. `_config_key_matches`
(`src/toas/runtime/operator_command_config_help.py`) resolves in four
tiers, and tier three is `key.casefold().startswith(query + ".")` at line
134. `generation` matches nine keys there, so the no-match branch at line
456 cannot fire for this input.
`tests/acceptance/steps/test_config_discovery_steps.py` already asserts
`"generation.thinking_mode =" in live` for that exact command, and
`scripts/check.sh` runs `pytest tests/acceptance -m acceptance` at line
19, so the assertion executes on every verification run. Direct execution:
6 passed.

An independent scheduled job spent 3m22s failing to reproduce the reported
defect. That is a cheap oracle the loop was not using deliberately.

The correction pass then committed the same error twice. A safety-net gap
was framed as the likely conclusion before `scripts/check.sh` was read. A
guessed `setup.cfg` and `pytest.ini` pair returned exit 2. Both were
inference ahead of observation, in the session whose purpose was
correcting inference.

The general rule: a finding written into a durable file must name the run
that produced it. An invented path in a command list and a false finding
in a task file are the same failure at different severity — a claim that
reads as observed and is not.

## `shell` argv[0] is the executable

I wrote `argv: ["tests/test_backend_policy.py"]` intending to read the file,
and the shell tried to execute it.

The tool signature is `shell (argv, cwd, timeout_s, env)` with no statement
that `argv[0]` names the program. Every other shape in the lane is
self-describing; this one requires knowing an unstated convention. One clause
in the definition — "`argv[0]` is the executable; remaining entries are
arguments" — removes the whole class.

## Script-shaped grants cannot be expressed

`./scripts/check.sh` was blocked twice with "override needed; stage in user
context to run unbounded", then ran on the retry. Blocked, ran, blocked, ran.
Each block converts an unattended step into a hard stop for the operator.

The operator tried to fix this directly:

```text
/shell add "./scripts/check.sh"
/shell: invalid exact grant; expected [A-Za-z0-9._+-]+
```

The character class excludes `/`, so a path-shaped grant is not merely
unapproved — it is inexpressible. There is no spelling of the repo's own
verification script that the grant system can accept.

Two things follow. The narrow one is that the exact-grant class should accept
path-shaped values, or accept a bare basename. The larger one is that the
block itself is the expensive part: the operator does not mind restaging,
what they mind is that it breaks the unattended lane over something they have
already decided to approve. An approval that cannot be expressed as an
approval is a design gap, not a safety feature.

## `replace_block`: less indent control is more

I specified `search_indent: 22` on a block whose real indentation was 16 and
20, and the match failed.

The operator's guidance is the useful part: prefer not to specify indent at
all. `replace_block` already does substantial indent matching, and can repair
some malformed YAML. Indent arguments are for the case where you are fixing a
bad indent, and then they need extra surrounding context to be unambiguous.
Specifying an indent you guessed at is strictly worse than letting the matcher
infer one.

Related and equally my fault: when the match did fail, the error included a
best-match region and a diff showing the real indentation. That is the answer,
delivered for free. I read enough to confirm the error was mine and then
switched to a Python patch script instead of re-issuing with the correct
indent. The harness handed back the exact value and I took the longer path.

## Identifier corruption in tool output

In one `rg` result, `thinking_budget_tokens` rendered as `n_tokens`
consistently, including inside the text of my own task file, which demonstrably
contains the correct string. A `replace_block` preview of the same file showed
real content, which is how I caught it.

Purposeful elision exists — credentials and similar material should not reach
inference or enter the record. This is not that. An identifier rewritten into a
shorter plausible identifier is capricious and arbitrary, and in a session
whose entire product is evidence it is worse than a visible failure. A
truncated or elided span should announce itself. A silently substituted
identifier cannot be distinguished from the real one at the point of use.

The same artifact appeared in a later `rg`, which is why the write above cites
`src/toas/assets/presentation/config.yaml` from a `replace_block` preview
rather than from search output.

## The process lesson

Four path or symbol guesses across the session were wrong:
`tests/test_config_parsing.py`, `operator_config_command_handlers.py`,
`assets/help/config.yaml` (real path is under `src/toas/`), and an
`argv`-as-program mistake.

All four came from guessing at names instead of searching. One query —
`rg -n "generation.cache_prompt" src/` — enumerated all six sites where
generation fields are registered, and I ran an equivalent sweep near turn
forty instead of turn one.

The general form: when the question is "how many places enumerate X," search
for a member of X and read the whole result. Do not discover them one function
at a time. Piecemeal discovery is not thoroughness, it is the same search
repeated at higher cost.

A related misattribution: I predicted both coverage misses would be
unreachable-code failures. One was (`config_parsing.py:148`, deleted). The
other (`operator_config_endpoint_ops.py:156`) was a live path with no tests —
a real gap, not dead code. I had wired a boundary two turns earlier and never
tested it, then explained the symptom away with a hypothesis about code I
had already written.
