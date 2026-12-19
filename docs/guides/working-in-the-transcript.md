# Working in the Transcript

This walkthrough covers five moves you end up using once you drive a real bugfix or refactor in TOAS with a local or mid-tier model. Everything here runs on one small Python repository (`demo-rates`) with a failing currency-conversion test in `tests/test_convert.py`.

The commands and output below come from `toas step` and `toas llm-input --envelope`. If you use Vim with `vim/plugin/toas.vim`, use `:ToasStep` (or `<leader>s`) wherever you see `toas step`.

---

## 1. Read in batches without losing file identity

Start a fresh transcript (`toas new fix-rates --edit`) and turn on `xtrace` defaults in a `## TOAS:CONTROL` turn:

```markdown
## TOAS:CONTROL
/config set shell.user_sections xtrace
/config set shell.assistant_sections xtrace
```

Step it once. `TOAS:CONTROL` turns apply session configuration and record durable history without entering the model's prompt:

````markdown
## TOAS:CONTROL

### RESULT [alpha.p1.o1 OK slash_command 94 tok]

```text toas-output kind=view source=command.config potency=inert
effective changes (session scope):
  shell.user_sections: auto -> xtrace

Persist in project defaults by editing .toas/config.toml (or toas.toml compatibility path).
Revert in-session with: /config set shell.user_sections auto
```
````

(The second `/config set` emits a matching block for `shell.assistant_sections`.)

With `shell.user_sections = xtrace` active, you can gather several files in one ordinary `bash exec` fence—`cd`, `cat`, `sed -n`, `grep`—without repeating `sections=xtrace` on the fence header:

````markdown
## TOAS:USER
We have a failing currency conversion test. Let's inspect the module and test file first.

```bash exec
cd src/rates
cat convert.py
cd ../../tests
sed -n '1,10p' test_convert.py
```
````

Running `toas step` executes the script under user authority and stops before calling the model:

`````markdown
## TOAS:USER

### RESULT [alpha.p1.o1 OK exec 14:10:01 14ms 498 tok]

[OK] exec: exit=0
combined output:
````text toas-output kind=stdout source=tool.exec potency=inert sections=xtrace
```python toas-output kind=file source="cat convert.py" potency=inert path=src/rates/convert.py block_id=ib_b4cf2a886b3d04be
"""Currency conversion helpers."""

RATES_PER_USD = {
    "USD": 1.0,
    "EUR": 0.92,
    "GBP": 0.79,
}


def convert(amount: float, src: str, dst: str) -> float:
    """Convert amount from src currency to dst currency."""
    if src not in RATES_PER_USD or dst not in RATES_PER_USD:
        raise ValueError(f"Unsupported currency: {src} -> {dst}")
    usd = amount * RATES_PER_USD[src]
    return round(usd * RATES_PER_USD[dst], 2)
```
```python toas-output kind=file source="sed -n 1,10p test_convert.py" potency=inert path=tests/test_convert.py line_start=1 line_end=9 block_id=ib_387d7da17f20ad1f
from rates.convert import convert


def test_usd_to_eur():
    assert convert(100.0, "USD", "EUR") == 92.0


def test_eur_to_usd():
    assert convert(92.0, "EUR", "USD") == 100.0
```
````
`````

Three things happened automatically:

- Silent `cd` commands were tracked and omitted from the result. Even though `cat` and `sed` only received bare filenames, the rendered headers carry workspace-relative `path=src/rates/convert.py` and `path=tests/test_convert.py`.
- Recognized file readers (`cat`, `head`, `tail`, `sed -n`) promoted into nested `kind=file` blocks with inferred language, line bounds, and a `block_id=` handle you or the model can reference later.
- If a file itself contains 3-backtick code blocks (such as a `README.md`), TOAS automatically widens the nested fence to 4 backticks and the outer wrapper to 5.

For a quick one-file read, the `$ ...` user shorthand (`$ cat src/rates/convert.py`) produces the same `kind=file` header and `block_id=` directly, without an outer wrapper.

One habit worth building early: when you want bounded output from a noisy command, put `max_lines=40` on the fence header (```` ```bash exec max_lines=40 ````) rather than piping through `| head -40`. Piping through `head` masks non-zero exit codes as `exit=0` unless `pipefail` is set, and it discards the tail instead of spilling it to `.toas/scratch/`.

---

## 2. Repair a model misfire in place

After you step again to let the model respond, local models occasionally slip back into their pre-trained tool-call format—especially once the transcript grows past 20k tokens. Here is an actual failure mode from a local Qwen model asked to use Markdown fences:

```markdown
## TOAS:ASSISTANT
Let me check every caller of `RATES_PER_USD` before editing.

<tool_call>
<function=bash exec>
grep -rn "RATES_PER_USD" src tests
</parameter>
</function>
</tool_call>
```

Because that block is neither a valid XML tool call nor an executable fence, `toas step` treats the turn as plain prose and emits a blank `## TOAS:USER` turn.

In a chat loop, replying "use a Markdown fence instead" leaves the broken `<tool_call>` block sitting in history where the model tends to mimic it again a few turns later. In TOAS, you have two ways out, depending on who is paying for tokens and how long a generation takes:

- **Edit the assistant turn in place** when you already see the command it meant to run. You skip a second model round-trip completely.
- **Redirect and prune** when the misfire is bigger than a quick fix: reply to put the model back on track, then delete (or channel-wrap, as in Move 4) both the misfired turn and your redirect once it recovers.

Here is the in-place edit:

````markdown
## TOAS:ASSISTANT
Let me check every caller of `RATES_PER_USD` before editing.

```bash exec
grep -rn "RATES_PER_USD" src tests
```
````

Then run `toas step`. Editing an already-aligned turn creates a sibling branch in `.toas/events.jsonl` rather than mutating the original record, executes the repaired fence immediately, and drops the malformed XML from the active lineage:

````markdown
## TOAS:USER

### RESULT [charlie.p1.o1 OK shell_script 14:10:34 12ms 688 tok]

[OK] shell_script: exit=0
Script path (scratch artifact): ".../.toas/scratch/sc_86e48c2c2eba20af.sh"
combined output:
```text toas-output kind=stdout source=tool.shell_script potency=inert sections=xtrace
$ grep -rn RATES_PER_USD src tests
src/rates/convert.py:3:RATES_PER_USD = {
src/rates/convert.py:12:    if src not in RATES_PER_USD or dst not in RATES_PER_USD:
src/rates/convert.py:14:    usd = amount * RATES_PER_USD[src]
src/rates/convert.py:15:    return round(usd * RATES_PER_USD[dst], 2)
```
````

---

## 3. Use the capability wall as a checkpoint

On the next generation turn, the model batches a `search`/`replace` edit and a test run:

````markdown
## TOAS:ASSISTANT
Found it — `convert()` multiplies by `RATES_PER_USD[src]` instead of dividing when normalizing to USD. Fixing that and running the tests:

```python search
    usd = amount * RATES_PER_USD[src]
    return round(usd * RATES_PER_USD[dst], 2)
```

```python replace path=src/rates/convert.py
    usd = amount / RATES_PER_USD[src]
    return round(usd * RATES_PER_USD[dst], 2)
```

```bash exec timeout_s=30
python -m pytest -q
```
````

When you step this turn, the `replace` fence lands cleanly, and the `bash exec` hits the assistant shell allowlist (`python` is not in the default `shell.allowed_commands`):

````markdown
## TOAS:USER

### RESULT [echo.p1.o1 OK replace_block 14:10:34 2ms 960 tok]

[OK] replace_block: replaced 1 block (.../src/rates/convert.py) lines 14-15
preview:
```text toas-output kind=result source=tool.replace_block potency=inert path=.../src/rates/convert.py
12:     if src not in RATES_PER_USD or dst not in RATES_PER_USD:
13:         raise ValueError(f"Unsupported currency: {src} -> {dst}")
14:     usd = amount / RATES_PER_USD[src]
15:     return round(usd * RATES_PER_USD[dst], 2)
```

## TOAS:USER

### RESULT [echo.p1.o2 ERROR shell_script 14:10:35 0ms 991 tok]

[ERROR] shell_script: tool shell_script disallows command: python (override needed; stage in user context to run unbounded)

## TOAS:USER

Retry failed operation (edit directly, then step):

```bash exec timeout_s=30
python -m pytest -q
```
````

Two things make this stop useful in practice:

- The `replace` already succeeded and stays on disk; you do not have to re-apply the edit.
- TOAS automatically staged the blocked command in a fresh `## TOAS:USER` turn. From there you have three choices:
  1. Step it as-is under user authority (user `bash exec` and `$ ...` are not bound by assistant grants).
  2. Edit the staged command first (for example, changing `python -m pytest -q` to `uv run pytest -q` with `max_lines=40`) and step it.
  3. Grant the command to the assistant for the rest of the session by stepping `/shell add python` in a `## TOAS:CONTROL` turn.

---

## 4. Wall off a dead-end detour in a closed channel

Suppose you step the staged `python -m pytest -q` and hit a couple of environment false starts—wrong Python binary, missing virtualenv, a typo—before realizing you wanted `uv run pytest -q`.

You do not have to leave those failed turns in the model's context, and you do not have to delete your notes from the file either. Wrap the detour in a closed inline channel and demote its inner headings to level 3 (`### TOAS:USER`, `#### RESULT`):

````markdown
## TOAS:CHANNEL detour

### TOAS:USER

Retry failed operation (edit directly, then step):

```bash exec timeout_s=30
python -m pytest -q
```

### TOAS:USER

#### RESULT [foxtrot.p1.o1 ERROR exec ...]
...

## /TOAS:CHANNEL

## TOAS:USER

```bash exec timeout_s=30 max_lines=40
uv run pytest -q
```
````

In Vim, `:ToasChannelFolds` lets you fold that `detour` block out of sight with `zc`.

When you step the clean `uv run pytest -q` turn below `## /TOAS:CHANNEL`:

- Mainline `toas step` ignores closed `## TOAS:CHANNEL ... ## /TOAS:CHANNEL` blocks completely.
- In `.toas/events.jsonl`, the new `uv run pytest -q` turn branches directly off the last mainline turn *before* the channel (`echo.p1.o2`). The original detour turns remain durable on their own abandoned sibling branch in the journal, so nothing is lost.
- If you ever want the wrapped block itself recorded on its own isolated channel lineage without triggering model generation, leave the channel open with an empty `### TOAS:ASSISTANT` at the end, step once (which syncs the channel turns as a no-op and emits `### TOAS:USER`), and then close `## /TOAS:CHANNEL`.

---

## 5. Check what the model will actually see

Whenever you have edited turns in place, changed config in `TOAS:CONTROL`, or walled off a detour in a closed channel, run:

```bash
toas llm-input --envelope
```

For the `demo-rates` session above, `toas llm-input --envelope` prints the exact sequence of messages that the next model call will receive:

`````markdown
## TOAS:USER

We have a failing currency conversion test. Let's inspect the module and test file first.

```bash exec
cd src/rates
cat convert.py
cd ../../tests
sed -n '1,10p' test_convert.py
```

### RESULT [alpha.p1.o1 OK exec 14:10:34 10ms 498 tok]
...

## TOAS:ASSISTANT

Let me check every caller of `RATES_PER_USD` before editing.

```bash exec
grep -rn "RATES_PER_USD" src tests
```

## TOAS:USER

### RESULT [charlie.p1.o1 OK shell_script 14:10:34 12ms 688 tok]
...

## TOAS:ASSISTANT

Found it — `convert()` multiplies by `RATES_PER_USD[src]` instead of dividing when normalizing to USD. Fixing that and running the tests:
...

## TOAS:USER

### RESULT [echo.p1.o1 OK replace_block 14:10:34 2ms 960 tok]
...

### RESULT [echo.p1.o2 ERROR shell_script 14:10:35 0ms 991 tok]
...

```bash exec timeout_s=30 max_lines=40
uv run pytest -q
```
`````

Every `TOAS:CONTROL` turn is omitted. The malformed `<tool_call>` XML is gone. The closed `detour` channel is gone. Adjacent user turns are coalesced into one turn. What reaches the model is a linear transcript of the active branch, while `.toas/events.jsonl` keeps the full branching history.

---

## Where to go next

- [docs/capabilities.md](../capabilities.md) — complete reference for CLI commands, slash commands, fence attributes, channels, and configuration.
- [docs/compaction-projections.md](../compaction-projections.md) — carrying a long session across context limits with `/compact` and `:ToasContinue`.
- [docs/executable-policy.md](../executable-policy.md) — writing payload-bound `.toas/policy.py` hooks for assistant execution.
