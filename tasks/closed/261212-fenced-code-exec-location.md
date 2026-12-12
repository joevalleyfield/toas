# Make fenced execution location visible

Filed as: 261212-fenced-code-exec-location
FKA:
AKA: fenced-code exec target, assigned execution location
Legacy index:
keywords: surface, implementation, historical, usability, transcript

## Operator report

Local TOAS dogfooding intake on 2026-12-12 reports that the default
fenced-code initiation prompt does not show how to write to a chosen
location. With no location supplied, the assigned location does not
round-trip to the assistant.

## Resolution

The baseline already used `cwd` for the child directory and resolved a
relative script `path` within it. `persist=true` kept the script; the
default removed the randomly named file after execution. The CLI journal
recorded the resolved `script_path` and `persist` in either case, but the
RESULT and the adopted model input omitted them.

The `code-fences` prompt now shows the explicit path and persistence
syntax. Python, PowerShell, and explicit-runtime script results render
the recorded path with a temporary or retained label. Quoting keeps
embedded control characters on a single line. The rendering uses journal
facts without changing file lifetimes or authorizing additional writes.

## Reproduction and acceptance

From an empty workspace with TOAS installed:

````sh
mkdir -p .toas work
toas prompt code-fences
cat > .toas/session.md <<'TRANSCRIPT'
## TOAS:ASSISTANT

```python exec
from pathlib import Path
print(Path.cwd().name)
```
TRANSCRIPT
cp .toas/session.md authored.md
TOAS_RPC_MODE=off toas step > step.out
cmp authored.md .toas/session.md
cp .toas/events.jsonl before-adoption.jsonl
sed -n '/^## TOAS:USER/,$p' step.out >> .toas/session.md
printf '\n## TOAS:USER\n\nContinue.\n' >> .toas/session.md
TOAS_RPC_MODE=off toas step --preview-request
cmp before-adoption.jsonl .toas/events.jsonl
````

Expect the prompt to explain `path` and `persist`. The default CLI
RESULT and adopted request contain `Script path (temporary)` with the
same absolute path as the tool result's `script_path`. That file is
absent after the step. In a fresh workspace, using a fence opener of
`python exec cwd=work path="named file.py" persist=true` reports the
retained path and leaves `work/named file.py` on disk.

Live CLI verification also covered a retained generated name, exit
status 7, and a workspace path containing a newline and a transcript
marker. All five replays preserved the authored file and journal during
inference preview. Tests cover the renderer shared by the three
materialized script lanes.

The repository check passed with 4,843 tests, 9 skips, 100.00% statement
coverage, all 17 acceptance cases, Ruff, and mypy. The initial sandboxed
run failed where loopback and Unix socket binds were denied. The same check
passed in a socket-capable run.
