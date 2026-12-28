import json

from toas.runtime import error_log as diagnostics
from toas.runtime.async_activity_store_api import error_log


def test_small_error_log_appends_without_rotating(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    log = tmp_path / ".toas" / "error.log"
    log.parent.mkdir()
    old = b"legacy line without trailing newline"
    log.write_bytes(old)

    error_log({"kind": "wrote"})

    original, appended = log.read_bytes().splitlines()
    assert original == old
    assert json.loads(appended)["kind"] == "wrote"
    assert not log.with_name("error.log.1").exists()


def test_large_error_log_rotates_and_caps_backups(tmp_path):
    log = tmp_path / ".toas" / "error.log"
    log.parent.mkdir()
    chunk = b"x" * (512 * 1024) + b"\n"

    for idx in range(5):
        log.write_bytes(f"gen-{idx}\n".encode() + chunk)
        error_log({"kind": f"after-{idx}"}, workdir=str(tmp_path))

    assert json.loads(log.read_bytes().strip())["kind"] == "after-4"
    assert log.with_name("error.log.1").read_bytes().startswith(b"gen-4\n")
    assert log.with_name("error.log.2").read_bytes().startswith(b"gen-3\n")
    assert log.with_name("error.log.3").read_bytes().startswith(b"gen-2\n")
    assert not log.with_name("error.log.4").exists()


def test_error_log_rotate_failure_preserves_appended_record(tmp_path, monkeypatch, caplog):
    log = tmp_path / ".toas" / "error.log"
    log.parent.mkdir()
    old = b"x" * (512 * 1024) + b"\n"
    log.write_bytes(old)

    def replace(source, destination):
        raise PermissionError(f"cannot replace {destination}")

    monkeypatch.setattr(diagnostics.os, "replace", replace)

    error_log({"kind": "wrote"}, workdir=str(tmp_path))

    original, appended = log.read_bytes().splitlines(keepends=True)
    assert original == old
    assert json.loads(appended)["kind"] == "wrote"
    assert "Could not rotate diagnostics" in caplog.text
