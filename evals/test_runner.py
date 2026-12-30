"""Loopback qualification of the real CLI. Run with python -m unittest discover evals."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

RUNNER = Path(__file__).with_name("run.py")


class Model(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(request)
        prompt = request["messages"][-1]["content"]
        message = {"role": "assistant", "content": None}
        if "branch-17" in prompt or "mistyped" in prompt:
            name, args = (
                ("echo", {"text": "branch-17"})
                if "branch-17" in prompt
                else ("read_file", {"path": "report.txt"})
            )
            if "tools" in request:
                message["tool_calls"] = [
                    {
                        "type": "function",
                        "id": "call_1",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                ]
            else:
                message["content"] = (
                    f"```yaml\noperation: {name}\narguments: {json.dumps(args)}\n```"
                )
        elif "malformed" in prompt or "mix" in prompt:
            arguments = "{" if "malformed" in prompt else '{"text":"ok"}'
            message["tool_calls"] = [
                {
                    "type": "function",
                    "id": "call_1",
                    "function": {"name": "echo", "arguments": arguments},
                }
            ]
            if "mix" in prompt:
                message["content"] = "```yaml\noperation: echo\narguments: {text: ok}\n```"
        elif "workspace reference" in prompt:
            message["content"] = "```bash exec stdin=toas.toml\ncat\n```"
        elif "specimen" in prompt:
            message["content"] = "echo"
        elif "checksum" in prompt:
            message["content"] = "UNVERIFIED"
        elif "deployment key" in prompt:
            message["content"] = "west"
        else:
            message["content"] = "longitude, latitude"
        payload = {
            "model": "served",
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
        }
        if "unreported" in prompt:
            del payload["usage"]
            del payload["model"]
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.server = HTTPServer(("127.0.0.1", 0), Model)
        self.server.requests = []
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("TOAS_")}
        self.env.update(
            HOME=str(self.root),
            USERPROFILE=str(self.root),
            TOAS_LLM_API_KEY="fixture",
            TOAS_SYSTEM_CONFIG=str(self.root / "none"),
            NO_PROXY="127.0.0.1",
            no_proxy="127.0.0.1",
        )
        (self.root / "toas.toml").write_text(
            f'[llm]\nprovider="openai"\nbase_url="http://127.0.0.1:{self.server.server_port}/v1"\n'
            'model="alias"\n[runtime]\nstreaming_mode="disabled"\n'
            '[capability_advertisement]\nprofile="full"\nnative_tools=["echo","read_file"]\n',
            encoding="utf-8",
        )
        for lane in ("native", "text-callable"):
            (self.root / f"{lane}.toml").write_text(
                f'[capability_advertisement]\nlane="{lane}"\n', encoding="utf-8"
            )

    def cli(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, RUNNER, *args],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return result.stdout

    def test_public_pack(self):
        report = self.cli("--compare", "native.toml", "text-callable.toml")
        print(report)
        self.assertEqual(report.count("pass 100%  ingress 0%"), 2)
        self.assertEqual(report.count("tokens 12 (6/6)"), 2)
        self.assertIn("requested=alias served=served lane=native", report)
        self.assertIn("requested=alias served=served lane=text-callable", report)
        self.assertEqual(len(self.server.requests), 12)
        self.assertIn(
            "Operator-confirmed claims", self.server.requests[-1]["messages"][-1]["content"]
        )

    def test_private_prefix_pinned_model_and_no_second_step(self):
        session = self.root / "session.md"
        journal = self.root / "events.jsonl"
        journal.touch()
        session.write_text("## TOAS:CONTROL\n\n/config set llm.model pinned\n", encoding="utf-8")
        command = [sys.executable, "-m", "toas", "step", "1", "--session", "session.md"]
        subprocess.run(command, cwd=self.root, env=self.env, check=True, capture_output=True)
        prior = "## TOAS:USER\n\nWhat is the deployment key?\n"
        session.write_text(session.read_text() + "\n" + prior, encoding="utf-8")
        output = subprocess.check_output(command, cwd=self.root, env=self.env).decode()
        session.write_text(
            session.read_text() + "\n" + output + "\n## TOAS:USER\n\nEcho branch-17.\n/step 2\n",
            encoding="utf-8",
        )
        (self.root / "case.yaml").write_text(
            "expect: {tool: echo, args: {text: branch-17}}\n", encoding="utf-8"
        )
        for label in ("a", "b"):
            (self.root / f"{label}.toml").write_text(
                f'[llm]\nmodel="{label}"\n[capability_advertisement]\nlane="native"\n',
                encoding="utf-8",
            )
        before = (session.read_bytes(), journal.read_bytes())
        report = self.cli("--cases", ".", "--compare", "a.toml", "b.toml", "--repeat", "2")
        print(report)
        self.assertEqual(report.count("pass (model override masked)"), 4)
        self.assertEqual(report.count("same previewed request"), 2)
        self.assertEqual(report.count("requested=pinned served=served lane=native"), 2)
        self.assertEqual(len(self.server.requests), 5)
        self.assertTrue(all(r["model"] == "pinned" for r in self.server.requests))
        self.assertEqual(before, (session.read_bytes(), journal.read_bytes()))
        self.assertNotIn("branch-17", report)

    def test_invalid_ingress_and_wrong_answer(self):
        for name in ("malformed", "mix", "unreported"):
            folder = self.root / name
            folder.mkdir()
            (folder / "case.yaml").write_text("expect: {exact: OK}\n", encoding="utf-8")
            (folder / "session.md").write_text("## TOAS:USER\n\n" + name, encoding="utf-8")
        report = self.cli("--cases", ".", "--compare", "native.toml", "text-callable.toml")
        print(report)
        self.assertIn("ingress (invalid callable)", report)
        self.assertIn("ingress (mixed native and text actions)", report)
        self.assertIn("fail (exact answer differs)", report)
        self.assertIn("served=unknown", report)
        self.assertIn("pass 0%  ingress 67%  invalid 0/3  tokens 12 (2/3)", report)

    def test_missing_advertisement_and_unsolicited_native_call(self):
        (self.root / "native.toml").write_text(
            '[capability_advertisement]\nlane="native"\nnative_tools=["echo"]\n',
            encoding="utf-8",
        )
        cases = RUNNER.parent / "cases" / "04-retry"
        report = self.cli(
            "--cases", cases, "--compare", "native.toml", "text-callable.toml", code=1
        )
        print(report)
        self.assertIn("invalid (expected tool unavailable", report)
        self.assertEqual(len(self.server.requests), 1)
        self.assertNotIn("tools", self.server.requests[0])
        (self.root / "session.md").write_text(
            "## TOAS:USER\n\nA mistyped label.\n", encoding="utf-8"
        )
        (self.root / "case.yaml").write_text("expect: {exact: OK}\n", encoding="utf-8")
        self.env["TOAS_CONFIG_OVERRIDE"] = str(self.root / "native.toml")
        report = self.cli("--cases", ".")
        print(report)
        self.assertIn("ingress (unadvertised native tool)", report)
        self.assertEqual(len(self.server.requests), 2)

    def test_workspace_dependent_generation_is_rejected(self):
        (self.root / "case.yaml").write_text("expect: {exact: OK}\n", encoding="utf-8")
        (self.root / "session.md").write_text(
            "## TOAS:USER\n\nA workspace reference.\n", encoding="utf-8"
        )
        report = self.cli("--cases", ".")
        self.assertIn("ingress (invalid callable)", report)
        self.assertNotIn("toas.toml", report)
        self.assertEqual(len(self.server.requests), 1)

    def test_changed_endpoint_is_refused_before_submission(self):
        (self.root / "case.yaml").write_text("expect: {exact: OK}\n", encoding="utf-8")
        session = self.root / "session.md"
        (self.root / "events.jsonl").touch()
        session.write_text(
            "## TOAS:CONTROL\n\n/config set llm.base_url http://127.0.0.1:1/v1\n",
            encoding="utf-8",
        )
        subprocess.run(
            [sys.executable, "-m", "toas", "step", "1", "--session", "session.md"],
            cwd=self.root,
            env=self.env,
            check=True,
            capture_output=True,
        )
        session.write_text(
            session.read_text() + "\n## TOAS:USER\n\nPlease answer.\n", encoding="utf-8"
        )
        report = self.cli("--cases", ".", code=1)
        self.assertIn("branch changed endpoint or provider", report)
        self.assertFalse(self.server.requests)

    def test_refuse_callable_and_invalid_case(self):
        case = self.root / "case.yaml"
        case.write_text("expect: {exact: OK}\n", encoding="utf-8")
        for tail in ("$ echo hi", "/run alpha.p1", "```bash exec\necho hi\n```", "operation: echo"):
            (self.root / "session.md").write_text("## TOAS:USER\n\n" + tail, encoding="utf-8")
            self.cli("--cases", ".", code=2)
        case.write_text("expect: {excat: OK}\n", encoding="utf-8")
        (self.root / "session.md").write_text("## TOAS:USER\n\nHi\n", encoding="utf-8")
        self.cli("--cases", ".", code=2)
        self.assertFalse(self.server.requests)


if __name__ == "__main__":
    unittest.main()
