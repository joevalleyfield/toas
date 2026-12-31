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
repository root. The local SSE fixture supplies a single mkdir request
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
