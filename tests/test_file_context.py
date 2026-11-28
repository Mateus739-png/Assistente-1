from pathlib import Path
import time

from automacoes.file_context import FileSearchContext
from automacoes.file_search import FileSearchResult


def _result(tmp_path, name, drive="C:"):
    path = tmp_path / name
    path.write_text("x", encoding="utf-8")
    return FileSearchResult(name, name, path, "file", "other", path.suffix, .9, "exact", True, drive)


def test_context_selects_positions_and_last(tmp_path):
    context = FileSearchContext()
    results = [_result(tmp_path, f"{name}.txt") for name in ("one", "two", "three")]
    context.remember("files", results)
    assert context.select("primeiro").name == "one.txt"
    assert context.select("second").name == "two.txt"
    assert context.select("último").name == "three.txt"


def test_context_rejects_ambiguous_unit_and_expires(tmp_path):
    now = [0.0]
    context = FileSearchContext(ttl_seconds=10, clock=lambda: now[0])
    context.remember("files", [_result(tmp_path, "one.txt", "E:"), _result(tmp_path, "two.txt", "E:")])
    assert context.select("unidade E:") is None
    now[0] = 11
    assert context.select("primeiro") is None
    assert context.session is None


def test_new_search_replaces_old_context(tmp_path):
    context = FileSearchContext()
    first = _result(tmp_path, "first.txt")
    second = _result(tmp_path, "second.txt")
    context.remember("first", [first])
    context.remember("second", [second])
    assert context.select("primeiro").name == "second.txt"
    assert context.session.query == "second"
