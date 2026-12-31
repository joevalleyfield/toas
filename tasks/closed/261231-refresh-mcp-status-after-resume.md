Filed as: 261231-refresh-mcp-status-after-resume
FKA:
AKA: MCP observation after offline resume
Legacy index:
keywords: runtime, correctness, mcp, offline, board
Related: `261230-mcp-bounded-dispatch`

# Refresh MCP run status and board after human resume

## Intent

Keep the original MCP connection open through human review. Both
`toas_run_status` and `toas://board` should show the current attempt for
the same run ID, including a new block if review is needed again.

## Reproduction

On d5e0493f with the project environment installed, run this from the
repository root using `TOAS_RPC_MODE=off uv run python -` with the code
on stdin. The local SSE fixture supplies a single mkdir request
and a final assistant reply. The workspace policy requires review.

```python
import subprocess, sys, tempfile
from pathlib import Path
sys.path.insert(0, "tests")
from test_mcp_dispatch import (
    connect_mcp, sse_llm_server, _write_config, _write_policy, _wait_for_status
)

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    _write_policy(root, "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
                        "policy = ExecutableGrantPolicy(default=False)\n")
    request = "```yaml\n- tool_name: exec\n  args:\n    argv: [mkdir, reports]\n```"
    with sse_llm_server([request, "Reports created."]) as (url, _, _):
        _write_config(root, url)
        with connect_mcp(root) as (client, _):
            run = client.call_tool("toas_offline_run", task="Create reports directory")[
                "result"]["structuredContent"]["run_id"]
            block = _wait_for_status(client, run, {"blocked"})["block"]["block_id"]
            subprocess.run([sys.executable, "-m", "toas", "offline", "resume",
                            block, "--reply", "allow", "--quiet"], cwd=root, check=True)
            assert (root / "reports").is_dir()
            print(client.call_tool("toas_run_status", run_id=run)["result"]["structuredContent"])
            print(client.read_resource("toas://board")["counts"])
```

Verified on the baseline. The original connection reported `blocked`
with the original ID and the new summary “Reports created.” The board
counted one attention surface. The append-only run sequence was
`started, blocked, running, started, succeeded`. A fresh connection
showed `succeeded`, no block and one ready surface.

## Acceptance

Compare both readers during and after resume, including a second pause.
Preserve live progress, cancellation ownership, observer scope and
read-only observation. Check the journal prefix and visible output.

## Resolution

An MCP worker publishes a blocked snapshot and stops. The CLI records
a resolution and reuses the same run ID. Both readers now recognize the
resolution in the shared run fold and follow subsequent journal records.
The worker still owns its original cancellation handle. Active workers
keep their live progress. Each record supplies its own detail, so an
earlier review cannot leak into a later start.

## Verification

`uv run pytest tests/test_mcp_dispatch.py --no-cov -k "denied_policy or resume_while"`
failed on the original connection before the fix and passed afterward.
With real stdio and a separate CLI process, both clients showed
`succeeded`, “Reports created.” and one ready surface. The journal prefix
was byte-identical. During a second trial, the model paused on
`mkdir notes` after approval of `mkdir reports`. Both boards showed the
new ID in attention. Denial left only `reports` and both views showed
“Reports ready. Notes skipped.” with no pending block. The tests also
hold the model reply open to inspect the active board, absence of stale
review data and ownership of cancellation.

The scratch workspace passed 46 focused tests with 100% statement
coverage across the three changed runtime modules, 18 acceptance scenarios
with one skipped, Ruff, formatting, mypy and the design ratchet. The
full sweep remains for primary verification. Scratch lacks Git tags
(`git tag` exited 128 in `test_validate_all_releases_passes_on_real_repo`).
The parallel host integration also timed out and the timing gate exceeded
its budget under load.

On the primary checkout with `247453d4`, the original and reopened
clients agreed on the second block ID, then reported success with no
pending block. Only `reports` was created. Both trials preserved the
journal prefix. The full macOS check passed with 10 workers, including
6,138 tests, 100% coverage, timing, 18 acceptance tests, lint, types,
workboard and metrics. The six-worker run exceeded the timing budget.

## Release Note

After `toas offline resume`, the original MCP client can poll the same
run ID and read the board to follow the continuation, including a new
review request or the final result.
