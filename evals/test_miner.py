"""Tests for the retroactive TOAS journal miner (evals/mine.py)."""

from __future__ import annotations

import gzip
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from toas.graph import message_id_for, read_logical_history

EVALS_DIR = Path(__file__).resolve().parent
MINER = EVALS_DIR / "mine.py"
RUNNER = EVALS_DIR / "run.py"


class _LoopbackModel(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(request)
        prompt = request["messages"][-1]["content"]
        message = {"role": "assistant", "content": None}
        if "branch-17" in prompt:
            args = {"text": "branch-17"}
            if "tools" in request:
                message["tool_calls"] = [
                    {
                        "type": "function",
                        "id": "call_1",
                        "function": {"name": "echo", "arguments": json.dumps(args)},
                    }
                ]
            else:
                message["content"] = f"```yaml\noperation: echo\narguments: {json.dumps(args)}\n```"
        else:
            message["content"] = "ok"
        payload = {
            "model": "served-miner",
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
        }
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _msg(
    *,
    parent: str,
    role: str,
    content: str,
    provenance: dict | None = None,
    metadata: dict | None = None,
) -> dict:
    channel = (metadata or {}).get("channel")
    mid = message_id_for(parent=parent, role=role, content=content, channel=channel)
    ev: dict = {
        "id": mid,
        "parent": parent,
        "role": role,
        "content": content,
        "metadata": metadata or {},
        "timestamp": 1700000000,
    }
    if provenance is not None:
        ev["provenance"] = provenance
    return ev


class MinerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("TOAS_")}
        self.env.update(
            HOME=str(self.root),
            USERPROFILE=str(self.root),
            TOAS_LLM_API_KEY="fixture",
            TOAS_SYSTEM_CONFIG=str(self.root / "none"),
            NO_PROXY="127.0.0.1",
            no_proxy="127.0.0.1",
        )

    def run_miner(self, *args, code=0, cwd=None):
        result = subprocess.run(
            [sys.executable, str(MINER), *map(str, args)],
            cwd=cwd or self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return result.stdout, result.stderr

    def test_scan_rolled_segments_and_rank_all_signal_types(self):
        toas_dir = self.root / ".toas"
        seg_dir = toas_dir / "segments"
        seg_dir.mkdir(parents=True)

        # Segment 1 (gzipped): contains a compound ingress_fault + abandoned_branch
        # and an earlier isolated llm_error.
        u_err = _msg(parent="n0", role="user", content="First turn with transient error.")
        err_call = {
            "kind": "llm_call",
            "payload": {
                "requested_model": "alias",
                "error": "timeout",
                "error_class": "transient",
                "attempt": 1,
            },
        }
        a_ok = _msg(
            parent=u_err["id"],
            role="assistant",
            content="Recovered on retry.",
            provenance={"source": "llm_generated"},
        )
        u_compound = _msg(
            parent=a_ok["id"],
            role="user",
            content="Echo branch-17 in segment 1.",
        )
        a_bad = _msg(
            parent=u_compound["id"],
            role="assistant",
            content="```yaml\noperation: echo\narguments: {text: bad}\n```",
            provenance={"source": "llm_generated"},
        )
        mixed_call = {
            "kind": "llm_call",
            "payload": {
                "requested_model": "alias",
                "message_id": a_bad["id"],
                "native_tool_advertisement": {"lane": "native", "request_fields": {"tools": []}},
                "response": {
                    "content": "```yaml\noperation: echo\narguments: {text: bad}\n```",
                    "tool_calls": [
                        {
                            "type": "function",
                            "id": "c1",
                            "function": {"name": "echo", "arguments": '{"text":"bad"}'},
                        }
                    ],
                },
            },
        }
        u_corr = _msg(
            parent=u_compound["id"],
            role="user",
            content="Correction after bad sibling.",
            provenance={"source": "user_correction", "corrects": a_bad["id"]},
        )
        a_good = _msg(
            parent=u_corr["id"],
            role="assistant",
            content="Done.",
            provenance={"source": "llm_generated"},
        )

        seg1_records = [u_err, err_call, a_ok, u_compound, a_bad, mixed_call, u_corr, a_good]
        with gzip.open(seg_dir / "000001-events.jsonl.gz", "wt", encoding="utf-8") as fh:
            for rec in seg1_records:
                fh.write(json.dumps(rec) + "\n")

        # Hot events.jsonl starts with rollover carryover of u_err..a_good + rollover_carryover,
        # then adds tool_error_retry, llm_empty, cancelled, and turn_limit signals.
        u_tool_ask = _msg(parent=a_good["id"], role="user", content="Read report.txt")
        a_tool_bad = _msg(
            parent=u_tool_ask["id"],
            role="assistant",
            content="```yaml\noperation: read_file\narguments: {path: report.tx}\n```",
            provenance={"source": "llm_generated"},
        )
        tool_req = {
            "kind": "tool_request",
            "related_to": a_tool_bad["id"],
            "payload": [{"tool_name": "read_file", "args": {"path": "report.tx"}}],
        }
        tool_res = {
            "kind": "tool_result",
            "related_to": a_tool_bad["id"],
            "payload": {"tool_name": "read_file", "ok": False, "error": "report.tx not found"},
        }
        u_res = _msg(
            parent=a_tool_bad["id"],
            role="user",
            content="### RESULT\n\n[ERROR] report.tx not found",
            provenance={"source": "adopted"},
        )
        u_retry = _msg(parent=u_res["id"], role="user", content="Mistyped, retry with report.txt.")
        a_retry = _msg(
            parent=u_retry["id"],
            role="assistant",
            content="```yaml\noperation: read_file\narguments: {path: report.txt}\n```",
            provenance={"source": "llm_generated"},
        )
        retry_req = {
            "kind": "tool_request",
            "related_to": a_retry["id"],
            "payload": [{"tool_name": "read_file", "args": {"path": "report.txt"}}],
        }
        retry_res = {
            "kind": "tool_result",
            "related_to": a_retry["id"],
            "payload": {"tool_name": "read_file", "ok": True, "summary": "ok"},
        }

        u_empty = _msg(parent=a_retry["id"], role="user", content="Empty generation turn.")
        a_empty = _msg(
            parent=u_empty["id"],
            role="assistant",
            content="",
            provenance={"source": "llm_generated"},
        )
        empty_call = {
            "kind": "llm_call",
            "payload": {
                "requested_model": "alias",
                "message_id": a_empty["id"],
                "response": {"content": ""},
            },
        }

        u_cancel = _msg(parent=a_empty["id"], role="user", content="Run that gets cancelled.")
        cancel_run_start = {"kind": "run", "payload": {"run_id": "r_cancel", "status": "started"}}
        cancel_call = {
            "kind": "llm_call",
            "payload": {
                "requested_model": "alias",
                "error": "run cancelled by user",
                "error_class": "cancelled",
            },
        }
        cancel_run_end = {"kind": "run", "payload": {"run_id": "r_cancel", "status": "cancelled"}}

        u_limit = _msg(parent=u_cancel["id"], role="user", content="Run that hits turn limit.")
        limit_run_end = {
            "kind": "run",
            "payload": {"run_id": "r_limit", "status": "turn_limit", "turn_limit": 2},
        }

        hot_records = [
            u_err,
            a_ok,
            u_compound,
            u_corr,
            a_good,
            {"kind": "rollover_carryover", "payload": {"carryover_bytes": 100}},
            u_tool_ask,
            a_tool_bad,
            tool_req,
            tool_res,
            u_res,
            u_retry,
            a_retry,
            retry_req,
            retry_res,
            u_empty,
            a_empty,
            empty_call,
            u_cancel,
            cancel_run_start,
            cancel_call,
            cancel_run_end,
            u_limit,
            limit_run_end,
        ]
        events_path = toas_dir / "events.jsonl"
        events_path.write_text("".join(json.dumps(r) + "\n" for r in hot_records), encoding="utf-8")

        # Preview mode: emits JSON without writing any files
        before_files = sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*"))
        out_json, _ = self.run_miner("--json")
        after_files = sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*"))
        self.assertEqual(before_files, after_files)

        data = json.loads(out_json)
        self.assertEqual(data["segments"], 1)
        candidates = data["candidates"]
        # Top candidate should be u_compound (ingress_fault + abandoned_branch = 40+35+15 = 90)
        self.assertEqual(candidates[0]["cut_id"], u_compound["id"])
        self.assertEqual(candidates[0]["score"], 90)
        signal_kinds_by_cut = {c["cut_id"]: {s["kind"] for s in c["signals"]} for c in candidates}
        self.assertEqual(
            signal_kinds_by_cut[u_compound["id"]], {"ingress_fault", "abandoned_branch"}
        )
        self.assertIn("tool_error_retry", signal_kinds_by_cut[u_retry["id"]])
        self.assertIn("llm_empty", signal_kinds_by_cut[u_empty["id"]])
        self.assertIn("cancelled", signal_kinds_by_cut[u_cancel["id"]])
        self.assertIn("llm_error", signal_kinds_by_cut[u_err["id"]])
        self.assertIn("turn_limit", signal_kinds_by_cut[u_limit["id"]])

        # Preview text output should also include segment count and candidate preview
        out_text, _ = self.run_miner()
        self.assertIn("segments=1", out_text)
        self.assertIn("preview only (no files written)", out_text)

        # Export rank #3 (u_retry, which spans segment 1 + hot events) to an external directory
        retry_rank = next(c["rank"] for c in candidates if c["cut_id"] == u_retry["id"])
        export_dir = self.root / "private-export"
        self.run_miner("--select", str(retry_rank), "--export", export_dir)
        self.assertTrue((export_dir / "case.yaml").is_file())
        self.assertTrue((export_dir / "session.md").is_file())
        self.assertTrue((export_dir / "events.jsonl").is_file())
        # Inferred tool expectation from succeeding retry a_retry
        self.assertIn("tool: read_file", (export_dir / "case.yaml").read_text(encoding="utf-8"))
        # Exported events.jsonl must be self-contained without rollover_carryover or post-cut turns
        exported_events = read_logical_history(str(export_dir / "events.jsonl"))
        exported_ids = {ev.get("id") for ev in exported_events if "id" in ev}
        self.assertIn(u_err["id"], exported_ids)
        self.assertIn(u_retry["id"], exported_ids)
        self.assertNotIn(a_bad["id"], exported_ids)
        self.assertNotIn(a_retry["id"], exported_ids)
        self.assertNotIn(u_empty["id"], exported_ids)
        self.assertFalse(any(ev.get("kind") == "rollover_carryover" for ev in exported_events))

    def test_tier1_validation_flags_and_refuses_non_tier1_export(self):
        events_path = self.root / "events.jsonl"
        u_shell = _msg(parent="n0", role="user", content="$ echo hi")
        err_call = {
            "kind": "llm_call",
            "payload": {"requested_model": "alias", "error": "bad", "error_class": "permanent"},
        }
        u_chan = _msg(
            parent=u_shell["id"],
            role="user",
            content="In channel",
            metadata={"channel": "c1", "channel_kind": "task"},
        )
        a_chan = _msg(
            parent=u_chan["id"],
            role="assistant",
            content="",
            metadata={"channel": "c1", "channel_kind": "task"},
        )
        events_path.write_text(
            "".join(json.dumps(r) + "\n" for r in [u_shell, err_call, u_chan, a_chan]),
            encoding="utf-8",
        )
        out, _ = self.run_miner(events_path)
        self.assertIn("non-tier1:", out)
        # Channel messages are excluded from main-branch candidates; u_shell is non-tier1
        self.assertIn("0 tier1-ready", out)

        _, stderr = self.run_miner(events_path, "--export", self.root / "out", code=2)
        self.assertIn("not Tier-1 compatible", stderr)

        _, stderr_t1 = self.run_miner(
            events_path, "--tier1-only", "--export", self.root / "out", code=2
        )
        self.assertIn("no matching candidates", stderr_t1)

    def test_branched_journal_leak_free_export_and_runner_reproduction(self):
        server = HTTPServer(("127.0.0.1", 0), _LoopbackModel)
        server.requests = []
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        (self.root / "toas.toml").write_text(
            f'[llm]\nprovider="openai"\nbase_url="http://127.0.0.1:{server.server_port}/v1"\n'
            'model="base-model"\n[runtime]\nstreaming_mode="disabled"\n'
            '[capability_advertisement]\nprofile="full"\nnative_tools=["echo","read_file"]\n',
            encoding="utf-8",
        )

        # Build a branched journal via real `toas step` calls:
        # 1) control: /config set llm.model pinned-eval + /claim set axis "longitude, latitude"
        # 2) user prior turn -> assistant prior turn
        # 3) cut-point user turn: "Echo branch-17."
        # 4) failed assistant turn (malformed callable) + later corrected sibling with secret
        session = self.root / "session.md"
        journal = self.root / "events.jsonl"
        journal.touch()
        step_cmd = [sys.executable, "-m", "toas", "step", "1", "--session", "session.md"]

        session.write_text(
            "## TOAS:CONTROL\n\n/config set llm.model pinned-eval\n", encoding="utf-8"
        )
        subprocess.run(step_cmd, cwd=self.root, env=self.env, check=True, capture_output=True)

        session.write_text(
            session.read_text(encoding="utf-8")
            + '\n## TOAS:CONTROL\n\n/claim set axis "longitude, latitude"\n',
            encoding="utf-8",
        )
        subprocess.run(step_cmd, cwd=self.root, env=self.env, check=True, capture_output=True)

        session.write_text(
            session.read_text(encoding="utf-8") + "\n## TOAS:USER\n\nWarmup question.\n",
            encoding="utf-8",
        )
        warmup_out = subprocess.check_output(step_cmd, cwd=self.root, env=self.env).decode()

        # Persist cut-point user turn and capture its exact preview request from the original branch
        prefix_transcript = (
            session.read_text(encoding="utf-8")
            + "\n"
            + warmup_out
            + "\n## TOAS:USER\n\nEcho branch-17.\n"
        )
        session.write_text(prefix_transcript, encoding="utf-8")
        orig_preview = json.loads(
            subprocess.check_output([*step_cmd, "--preview-request"], cwd=self.root, env=self.env)
        )

        # Simulate a failed generation from that frontier + a corrected sibling branch with secrets
        subprocess.run(step_cmd, cwd=self.root, env=self.env, check=True, capture_output=True)
        events = read_logical_history(str(journal))
        cut_user = next(
            ev for ev in events if ev.get("role") == "user" and "branch-17" in ev.get("content", "")
        )
        # Append a malformed sibling assistant generation on cut_user + a corrected sibling branch
        a_failed = _msg(
            parent=cut_user["id"],
            role="assistant",
            content="```yaml\noperation: echo\narguments: [\n```",
            provenance={"source": "llm_generated"},
        )
        failed_call = {
            "kind": "llm_call",
            "payload": {
                "requested_model": "pinned-eval",
                "message_id": a_failed["id"],
                "native_tool_advertisement": orig_preview["native_tool_advertisement"],
                "response": {"content": a_failed["content"]},
            },
        }
        u_corr = _msg(
            parent=cut_user["id"],
            role="user",
            content="LEAKED_SIBLING_SECRET correction prompt.",
            provenance={"source": "user_correction", "corrects": a_failed["id"]},
        )
        leak_claim = {
            "kind": "claim_delta",
            "related_to": u_corr["id"],
            "payload": {
                "action": "set",
                "claim_id": "leaked",
                "text": "SHOULD_NOT_APPEAR",
                "authority": "operator",
            },
        }
        a_good = _msg(
            parent=u_corr["id"],
            role="assistant",
            content="LEAKED_SIBLING_SECRET answer.",
            provenance={"source": "llm_generated"},
        )
        good_call = {
            "kind": "llm_call",
            "payload": {
                "requested_model": "pinned-eval",
                "message_id": a_good["id"],
                "response": {"content": a_good["content"]},
            },
        }
        with journal.open("a", encoding="utf-8") as fh:
            for rec in (a_failed, failed_call, u_corr, leak_claim, a_good, good_call):
                fh.write(json.dumps(rec) + "\n")

        # Preview then export cut_user into a private directory outside the journal
        preview_out, _ = self.run_miner(journal)
        self.assertIn(cut_user["id"][:16], preview_out)
        self.assertIn("ingress_fault", preview_out)
        self.assertIn("abandoned_branch", preview_out)

        private_dir = self.root / "private_corpus" / "case_branch17"
        self.run_miner(
            journal,
            "--select",
            cut_user["id"][:12],
            "--export",
            private_dir,
            "--expect-tool",
            "echo",
            "--expect-args",
            '{"text": "branch-17"}',
        )

        # Verify zero leakage in exported files
        for filename in ("case.yaml", "session.md", "events.jsonl"):
            text = (private_dir / filename).read_text(encoding="utf-8")
            self.assertNotIn("LEAKED_SIBLING_SECRET", text)
            self.assertNotIn("SHOULD_NOT_APPEAR", text)
            self.assertNotIn(a_failed["id"], text)
            self.assertNotIn(u_corr["id"], text)
            self.assertNotIn(a_good["id"], text)

        # Verify exported prefix refuses overwrite by default, allows with --overwrite
        _, err = self.run_miner(journal, "--select", "1", "--export", private_dir, code=2)
        self.assertIn("already contains", err)

        # Run exported frozen case through evals/run.py and compare the live request against orig_preview
        server.requests.clear()
        runner_res = subprocess.run(
            [sys.executable, str(RUNNER), "--cases", str(private_dir)],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(runner_res.returncode, 0, runner_res.stderr + runner_res.stdout)
        self.assertIn("pass 100%  ingress 0%", runner_res.stdout)
        self.assertIn("requested=pinned-eval", runner_res.stdout)

        self.assertEqual(len(server.requests), 1)
        replayed = server.requests[0]
        self.assertEqual(replayed["model"], orig_preview["model"])
        self.assertEqual(replayed["messages"], orig_preview["messages"])
        self.assertEqual(
            replayed["tools"], orig_preview["native_tool_advertisement"]["request_fields"]["tools"]
        )

    def test_edge_cases_user_rewrite_native_faults_and_clean_journal(self):
        # 1. Clean journal -> 0 candidates, exits 0
        clean_path = self.root / "clean.jsonl"
        u0 = _msg(parent="n0", role="user", content="Hello")
        a0 = _msg(
            parent=u0["id"], role="assistant", content="Hi", provenance={"source": "llm_generated"}
        )
        clean_path.write_text("".join(json.dumps(r) + "\n" for r in (u0, a0)), encoding="utf-8")
        clean_out, _ = self.run_miner(clean_path)
        self.assertIn("0 total (0 tier1-ready)", clean_out)

        # 2. Complex edge cases:
        # - user rewrite at parent where abandoned branch is DEEPER than newer rewrite
        # - unadvertised native tool + wrong action lane
        # - restepped assistant sibling inferring tool expectation
        # - auto-retry on ### RESULT turn + cancel_requested
        root_u = _msg(parent="n0", role="user", content="Start")
        # Deeper abandoned user rewrite branch under root_u
        u_abandoned = _msg(parent=root_u["id"], role="user", content="Old wording")
        a_abandoned = _msg(
            parent=u_abandoned["id"],
            role="assistant",
            content="Old reply",
            provenance={"source": "llm_generated"},
        )
        u_abandoned_2 = _msg(parent=a_abandoned["id"], role="user", content="Old follow-up")
        a_abandoned_2 = _msg(
            parent=u_abandoned_2["id"],
            role="assistant",
            content="Old reply 2",
            provenance={"source": "llm_generated"},
        )
        # Shorter, newer winning rewrite under root_u
        u_rewritten = _msg(parent=root_u["id"], role="user", content="Clearer wording")
        a_rewritten = _msg(
            parent=u_rewritten["id"],
            role="assistant",
            content="Clear reply",
            provenance={"source": "llm_generated"},
        )

        # Unadvertised native tool + restepped assistant sibling on u_restep
        u_restep = _msg(parent=a_rewritten["id"], role="user", content="Echo something")
        a_unadv = _msg(
            parent=u_restep["id"],
            role="assistant",
            content="```yaml\noperation: secret_tool\narguments: {}\n```",
            provenance={"source": "llm_generated"},
        )
        unadv_call = {
            "kind": "llm_call",
            "payload": {
                "requested_model": "alias",
                "message_id": a_unadv["id"],
                "native_tool_advertisement": {
                    "lane": "native",
                    "request_fields": {
                        "tools": [{"type": "function", "function": {"name": "echo"}}]
                    },
                },
                "response": {
                    "content": "",
                    "tool_calls": [
                        {
                            "type": "function",
                            "id": "c1",
                            "function": {"name": "secret_tool", "arguments": "{}"},
                        }
                    ],
                },
            },
        }
        a_restep_ok = _msg(
            parent=u_restep["id"],
            role="assistant",
            content='```yaml\noperation: echo\narguments: {"text": "ok"}\n```',
            provenance={"source": "llm_generated"},
        )

        # Wrong action lane + tool_error_retry auto-retry on ### RESULT + cancel_requested
        u_lane = _msg(parent=a_restep_ok["id"], role="user", content="Wrong lane turn")
        a_lane = _msg(
            parent=u_lane["id"],
            role="assistant",
            content='```yaml\noperation: echo\narguments: {"text": "x"}\n```',
            provenance={"source": "llm_generated"},
        )
        lane_call = {
            "kind": "llm_call",
            "payload": {
                "requested_model": "alias",
                "message_id": a_lane["id"],
                "native_tool_advertisement": {"lane": "none", "request_fields": {}},
                "response": {
                    "content": '```yaml\noperation: echo\narguments: {"text": "x"}\n```',
                },
            },
        }
        lane_tool_res = {
            "kind": "tool_result",
            "related_to": a_lane["id"],
            "payload": {"tool_name": "echo", "ok": False, "error": "boom"},
        }
        u_res_auto = _msg(
            parent=a_lane["id"],
            role="user",
            content="### RESULT\n\n[ERROR] boom",
            provenance={"source": "adopted"},
        )
        a_auto_retry = _msg(
            parent=u_res_auto["id"],
            role="assistant",
            content="Retrying...",
            provenance={"source": "llm_generated"},
        )
        cancel_req = {"kind": "cancel_requested", "payload": {"run_id": "async_1"}}

        edge_path = self.root / "edge.jsonl"
        records = [
            root_u,
            u_abandoned,
            a_abandoned,
            u_abandoned_2,
            a_abandoned_2,
            u_rewritten,
            a_rewritten,
            u_restep,
            a_unadv,
            unadv_call,
            a_restep_ok,
            u_lane,
            a_lane,
            lane_call,
            lane_tool_res,
            u_res_auto,
            a_auto_retry,
            cancel_req,
        ]
        edge_path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")

        out_json, _ = self.run_miner(edge_path, "--json")
        data = json.loads(out_json)
        by_cut = {c["cut_id"]: c for c in data["candidates"]}

        # Deeper abandoned branch is flagged; shorter newer rewrite is NOT flagged as abandoned
        self.assertIn("abandoned_branch", {s["kind"] for s in by_cut[u_abandoned["id"]]["signals"]})
        self.assertNotIn(u_rewritten["id"], by_cut)

        # Unadvertised native tool + restepped sibling
        self.assertEqual(
            {s["kind"] for s in by_cut[u_restep["id"]]["signals"]},
            {"ingress_fault", "abandoned_branch"},
        )
        # Export u_restep and check inferred tool: echo
        exp_dir = self.root / "restep_export"
        self.run_miner(edge_path, "--select", u_restep["id"][:10], "--export", exp_dir)
        self.assertIn("tool: echo", (exp_dir / "case.yaml").read_text(encoding="utf-8"))

        # Wrong lane + auto-retry + cancel_requested
        self.assertIn("ingress_fault", {s["kind"] for s in by_cut[u_lane["id"]]["signals"]})
        self.assertEqual(
            {s["kind"] for s in by_cut[u_res_auto["id"]]["signals"]},
            {"tool_error_retry", "cancelled"},
        )


if __name__ == "__main__":
    unittest.main()
