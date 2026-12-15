import json
import sys
import time

from toas.runtime import error_log as diagnostics
from toas.runtime.async_activity_store_api import error_log


def test_large_error_log_prunes_only_expired_timestamped_records(tmp_path):
    now = time.time()
    log = tmp_path / ".toas" / "error.log"
    log.parent.mkdir()
    old = json.dumps({"ts": now - 15 * 86400, "text": "x" * (512 * 1024)}).encode()
    recent = json.dumps({"ts": now - 13 * 86400, "text": "retain"}).encode()
    preserved = [
        recent,
        b"legacy message \xff",
        b'legacy prefix\r{"ts":1}',
        b"null",
        b'{"ts": "unknown"}',
        b'{"ts": true}',
        b'{"ts":-Infinity}',
    ]
    log.write_bytes(b"\n".join([old, *preserved]))
    log.chmod(0o640)

    error_log({"kind": "wrote"}, workdir=str(tmp_path))

    *existing, appended, empty = log.read_bytes().split(b"\n")
    assert not empty
    assert existing == preserved
    assert json.loads(appended)["kind"] == "wrote"
    if sys.platform != "win32":
        assert log.stat().st_mode & 0o777 == 0o640


def test_small_error_log_appends_without_pruning(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    log = tmp_path / ".toas" / "error.log"
    log.parent.mkdir()
    old = json.dumps({"ts": 1}).encode() + b"\n"
    log.write_bytes(old)

    error_log({"kind": "wrote"})

    original, appended = log.read_bytes().splitlines(keepends=True)
    assert original == old
    assert json.loads(appended)["kind"] == "wrote"


def test_large_error_log_keeps_all_records_if_none_expired(tmp_path):
    log = tmp_path / ".toas" / "error.log"
    log.parent.mkdir()
    recent = json.dumps({"ts": time.time(), "text": "x" * (512 * 1024)}).encode() + b"\n"
    log.write_bytes(recent)

    error_log({"kind": "wrote"}, workdir=str(tmp_path))

    original, appended = log.read_bytes().splitlines(keepends=True)
    assert original == recent
    assert json.loads(appended)["kind"] == "wrote"


def test_error_log_replace_failure_preserves_appended_record(tmp_path, monkeypatch, caplog):
    log = tmp_path / ".toas" / "error.log"
    log.parent.mkdir()
    old = json.dumps({"ts": 1, "text": "x" * (512 * 1024)}).encode() + b"\n"
    log.write_bytes(old)

    def replace(source, destination):
        raise PermissionError(f"cannot replace {destination}")

    monkeypatch.setattr(diagnostics.os, "replace", replace)

    error_log({"kind": "wrote"}, workdir=str(tmp_path))

    original, appended = log.read_bytes().splitlines(keepends=True)
    assert original == old
    assert json.loads(appended)["kind"] == "wrote"
    assert "Could not prune diagnostics" in caplog.text
    assert list(log.parent.glob(".error.log.*")) == [log.parent / ".error.log.lock"]
