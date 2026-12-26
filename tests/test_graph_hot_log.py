from pathlib import Path

import pytest

from toas import graph_hot_log
from toas.graph import read_log
from toas.graph_hot_log import HotLogReader


def test_hot_snapshot_append_and_rotation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "events.jsonl"
    reader = HotLogReader()
    assert reader.read(path) == []
    path.write_bytes(b'{"kind":"one"}\n')
    before = reader.read(path)
    assert reader.read(path) is before
    with path.open("ab") as stream:
        stream.write('{"kind":"two\u2028more"}\r\n'.encode())
    with monkeypatch.context() as patched:
        patched.setattr(graph_hot_log, "read_log", lambda _: pytest.fail("full read on append"))
        after = reader.read(path)
    assert before == [{"kind": "one"}]
    assert after == read_log(str(path))
    replacement = tmp_path / "rotated"
    replacement.write_bytes(b'{"kind":"new"}\n' + path.read_bytes())
    replacement.replace(path)
    assert reader.read(path) == read_log(str(path))
    path.write_bytes(b"")
    assert reader.read(path) == []
    path.write_bytes(b'{"kind":"fresh"}\n')
    assert reader.read(path) == [{"kind": "fresh"}]
    path.unlink()
    assert reader.read(path) == []


def test_incomplete_tail_is_reparsed_as_one_line(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    reader = HotLogReader()
    path.write_bytes(b'{"kind":"one"}')
    assert reader.read(path) == [{"kind": "one"}]
    with path.open("ab") as stream:
        stream.write(b'{"kind":"two"}\n')
    with pytest.raises(ValueError):
        reader.read(path)
    path.write_bytes(b'{"kind":"one"}\n')
    assert reader.read(path) == [{"kind": "one"}]
    with path.open("ab") as stream:
        stream.write(b'{"kind":"\xc3')
    with pytest.raises(ValueError):
        reader.read(path)
    with path.open("ab") as stream:
        stream.write(b'\xa9"}\n')
    assert reader.read(path) == read_log(str(path))


def test_snapshot_changed_during_read_is_never_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "events.jsonl"
    path.write_bytes(b'{"kind":"one"}\n')
    reader = HotLogReader()

    def read_then_append(name: str) -> list[dict]:
        result = read_log(name)
        with path.open("ab") as stream:
            stream.write(b'{"kind":"appended"}\n')
        return result

    with monkeypatch.context() as patched:
        patched.setattr(graph_hot_log, "read_log", read_then_append)
        assert reader.read(path) == [{"kind": "one"}, {"kind": "appended"}]
    assert reader.read(path) == read_log(str(path))
