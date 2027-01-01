import json
import os
import subprocess
import sys
from contextlib import contextmanager

import pytest

from toas.graph_rotation_edges import rollover_carryover_temp_path
from toas.runtime.control_plane_journal import write_surface_run_record

pytestmark = pytest.mark.slow

_INIT = {
    "protocolVersion": "2025-11-25",
    "capabilities": {},
    "clientInfo": {"name": "test", "version": "1"},
}
_CLAIM = '## TOAS:CONTROL\n/claim set source "{}"\n'


def cli(root, *args):
    return subprocess.check_output([sys.executable, "-m", "toas", *args], cwd=root, timeout=10)


class Client:
    def __init__(self, server):
        self.server = server
        self.number = 0

    def send(self, message):
        self.server.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        self.server.stdin.flush()

    def receive(self, request_id):
        response = json.loads(self.server.stdout.readline())
        assert response["jsonrpc"] == "2.0"
        assert response["id"] == request_id
        return response

    def request(self, method, **params):
        self.number += 1
        self.send({"id": self.number, "method": method, "params": params})
        return self.receive(self.number)

    def read(self, uri):
        [item] = self.request("resources/read", uri=uri)["result"]["contents"]
        assert item["uri"] == uri
        return item["text"] if item["mimeType"] == "text/markdown" else json.loads(item["text"])


@contextmanager
def connect(root, *, initialize=True):
    with subprocess.Popen(
        [sys.executable, "-m", "toas", "mcp", "serve", "--workdir", str(root)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        cwd=root.parent,
    ) as server:
        client = Client(server)
        if initialize:
            client.request("initialize", **_INIT)
            client.send({"method": "notifications/initialized"})
        yield client
        server.stdin.close()
        assert server.wait(timeout=5) == 0
        assert server.stdout.read() == b""


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    root = tmp_path / "東京 workspace"
    state = root / ".toas"
    state.mkdir(parents=True)
    return state


def test_stdio_lifecycle_and_errors(state):
    with connect(state.parent, initialize=False) as client:
        client.server.stdin.write(b"\xff\n[]\n")
        client.server.stdin.flush()
        assert client.receive(None)["error"]["code"] == -32700
        assert client.receive(None)["error"]["code"] == -32600
        client.send({"id": False, "method": "ping"})
        assert client.receive(None)["error"]["code"] == -32600
        client.send({"id": "π", "method": "ping", "params": []})
        assert client.receive("π")["error"]["code"] == -32602
        client.send({"method": "notifications/initialized"})
        assert client.request("ping")["result"] == {}
        assert client.request("initialize")["error"]["code"] == -32602
        result = client.request("initialize", **{**_INIT, "protocolVersion": "future"})["result"]
        assert result["protocolVersion"] == "2025-11-25"
        assert result["capabilities"] == {"resources": {}, "tools": {}}
        assert client.request("resources/list")["error"]["code"] == -32002
        client.send({"method": "notifications/initialized"})
        client.send({"method": "notifications/unknown"})
        assert client.request("resources/templates/list")["result"] == {"resourceTemplates": []}
        assert client.request("resources/list", cursor="next")["error"]["code"] == -32602
        assert client.request("prompts/list")["error"]["code"] == -32601
        assert client.request("tools/list", cursor="next")["error"]["code"] == -32602
        assert client.request("tools/call")["error"]["code"] == -32602
        assert client.request("resources/read")["error"]["code"] == -32602
        assert client.request("resources/read", uri="toas://board")["result"]
        (state / "events.jsonl").write_text("malformed", encoding="utf-8")
        assert client.request("resources/read", uri="toas://board")["error"]["code"] == -32603
        assert client.request("ping")["result"] == {}


def test_real_saved_branches_and_board(state):
    root = state.parent
    first = state / "session.md"
    second = state / "other.md"
    first.write_text(_CLAIM.format("blüe 東京"), encoding="utf-8")
    second.write_text(_CLAIM.format("green"), encoding="utf-8")
    for path in (first, second):
        cli(root, "step", "--session", path.relative_to(root).as_posix())
    journal = state / "events.jsonl"
    write_surface_run_record(journal, run_id="one", status="succeeded", session_path=first)
    expected_board = json.loads(cli(root, "board", "--json"))
    expected_outline = json.loads(cli(root, "outline", ".toas/session.md", "--json"))
    staged = rollover_carryover_temp_path(journal)
    staged.write_bytes(b"staged")
    with connect(root) as client:
        saved = {p: p.read_bytes() for p in state.iterdir() if p.is_file()}
        listed = client.request("resources/list")["result"]["resources"]
        assert {item["uri"] for item in listed} == {
            "toas://board",
            *(
                f"toas://{view}/.toas/{p.name}"
                for view in ("session", "claims", "outline")
                for p in (first, second)
            ),
        }
        board = client.read("toas://board")
        assert board["surfaces"][0]["session_path"] == expected_board["surfaces"][0]["session_path"]
        assert (
            board["surfaces"][0]["run"]["run_id"] == expected_board["surfaces"][0]["run"]["run_id"]
        )
        assert board["counts"]["ready"] == 1
        assert board["observer"]["scope"] == expected_board["observer"]["scope"]
        assert client.read("toas://outline/.toas/session.md") == expected_outline
        for name, color in (("session.md", "blüe 東京"), ("other.md", "green")):
            claims = client.read(f"toas://claims/.toas/{name}")
            assert claims["complete"] and not claims["ambiguous"]
            assert claims["claims"] == {"source": {"text": color, "authority": "operator"}}
        assert saved == {p: p.read_bytes() for p in state.iterdir() if p.is_file()}
        draft = (
            first.read_bytes()
            + _CLAIM.format("draft").encode()
            + b"## TOAS:USER\r\n$ echo bad > effect\r\n"
        )
        first.write_bytes(draft)
        assert client.read("toas://session/.toas/session.md") == draft.decode()
        assert client.read("toas://outline/.toas/session.md")["turn_count"] == 3
        claims = client.read("toas://claims/.toas/session.md")
        assert not claims["complete"] and claims["aligned_turns"] == 1
        assert claims["claims"]["source"]["text"] == "blüe 東京"
        assert first.read_bytes() == draft
        assert journal.read_bytes() == saved[journal]
        assert not (root / "effect").exists()
        first.unlink()
        assert (
            client.request("resources/read", uri="toas://session/.toas/session.md")["error"]["code"]
            == -32002
        )


def test_confinement_and_discovery(state):
    root = state.parent
    outside = root.parent / "outside.md"
    outside.write_text(_CLAIM.format("private"), encoding="utf-8")
    (state / "東京 notes.md").write_text(_CLAIM.format("draft"), encoding="utf-8", newline="\n")
    (state / "notes.md").write_text("# plain Markdown", encoding="utf-8")
    (state / "bad.md").write_bytes(b"\xff")
    (state / "directory.md").mkdir()
    os.link(outside, state / "hardlink.md")
    if os.name != "nt":
        (state / "symlink.md").symlink_to(outside)
    with connect(root) as client:
        name = "%E6%9D%B1%E4%BA%AC%20notes.md"
        assert client.read("toas://session/.toas/" + name) == _CLAIM.format("draft")
        claims = client.read("toas://claims/.toas/" + name)
        assert claims["head"] is None and not claims["complete"] and claims["claims"] == {}
        for path in (
            ".toas/notes.md",
            ".toas/bad.md",
            ".toas/directory.md",
            ".toas/hardlink.md",
            ".toas/symlink.md",
            "../outside.md",
            ".toas/%2e%2e%2f%2e%2e%2foutside.md",
            "%252e%252e/outside.md",
            "/outside.md",
            "C:%5Coutside.md",
            "/c/tmp/outside.md",
            ".toas/../../outside.md",
            ".toas/%5c..%5coutside.md",
            ".toas/config.toml",
            ".toas/" + name + "?workdir=..",
        ):
            assert (
                client.request("resources/read", uri="toas://session/" + path)["error"]["code"]
                == -32002
            )
        (state / "events.jsonl").mkdir()
        assert client.request("resources/read", uri="toas://board")["error"]["code"] == -32002
        if os.name != "nt":
            state.rename(root / "moved")
            state.symlink_to(root.parent, target_is_directory=True)
            assert client.request("resources/list")["error"]["code"] == -32002


def test_inherited_and_ambiguous_claims(state):
    root = state.parent
    source = state / "session.md"
    source.write_text(_CLAIM.format("base"), encoding="utf-8")
    cli(root, "step")
    journal = state / "events.jsonl"
    base = json.loads(journal.read_bytes().splitlines()[0])
    successor = state / "next.md"
    successor.write_text("## TOAS:USER\nnext\n", encoding="utf-8")
    records = [
        {
            "kind": "session_successor",
            "payload": {"successor_path": ".toas/next.md", "continuation_parent_id": base["id"]},
        },
        {"id": "n1", "parent": base["id"], "role": "user", "content": "next"},
    ]
    with journal.open("a", encoding="utf-8") as out:
        for record in records:
            out.write(json.dumps(record) + "\n")
    with connect(root) as client:
        claims = client.read("toas://claims/.toas/next.md")
        assert claims["complete"] and claims["head"] == "n1"
        assert claims["claims"]["source"]["text"] == "base"
        with journal.open("a", encoding="utf-8") as out:
            out.write(json.dumps({**records[-1], "id": "n2"}) + "\n")
        claims = client.read("toas://claims/.toas/next.md")
        assert claims["ambiguous"] and not claims["complete"] and claims["claims"] == {}


@pytest.mark.parametrize(
    "args", [[], ["serve", "--workdir", "missing"], ["serve", "--workdir", ".toas"]]
)
def test_cli_rejects_invalid_launch(state, args):
    (state / ".toas").mkdir()
    (state / ".toas" / "events.jsonl").mkdir()
    result = subprocess.run(
        [sys.executable, "-m", "toas", "mcp", *args],
        cwd=state.parent,
        capture_output=True,
        timeout=20 if sys.platform == "win32" else 5,
    )
    assert result.returncode == 2 and not result.stdout
