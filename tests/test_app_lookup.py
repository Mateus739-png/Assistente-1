from pathlib import Path

from automacoes import app_lookup
from automacoes.app_lookup import search_indexed_applications
from automacoes.indice_store import IndexRecord, IndexStore


def test_search_index_matches_partial_name_and_executable(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    executable = tmp_path / "D Drive" / "Meu Editor.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"MZ")
    store.upsert(IndexRecord(
        name="Meu Editor.exe",
        path=str(executable),
        record_type="application",
        aliases=["editor", "meu editor"],
        validated_path=True,
    ))

    assert search_indexed_applications("editor", store=store)[0].path.name == "Meu Editor.exe"
    assert search_indexed_applications("Meu Editor.exe", store=store)[0].score >= .9


def test_search_discards_missing_and_duplicate_targets(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    executable = tmp_path / "portable.exe"
    executable.write_bytes(b"MZ")
    store.upsert(IndexRecord(name="portable.exe", path=str(executable), record_type="application", validated_path=True))
    store.upsert(IndexRecord(name="Portable", path=str(executable), record_type="application", validated_path=True))
    missing = tmp_path / "missing.exe"
    store.upsert(IndexRecord(name="missing.exe", path=str(missing), record_type="application", exists=True, validated_path=True))

    results = search_indexed_applications("portable", store=store)
    assert len(results) == 1
    assert results[0].path == executable.resolve()
    assert not search_indexed_applications("missing", store=store)


def test_environment_variables_and_spaces_are_expanded(monkeypatch, tmp_path):
    executable = tmp_path / "Pasta com espaços" / "App.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"MZ")
    monkeypatch.setenv("JARVIS_APP_HOME", str(executable.parent))

    expanded = app_lookup.expand_windows_path(r"%JARVIS_APP_HOME%\App.exe")
    assert expanded == executable


def test_shortcut_without_windows_resolver_is_rejected(tmp_path):
    shortcut = tmp_path / "quebrado.lnk"
    shortcut.write_text("invalid", encoding="utf-8")
    assert app_lookup.resolve_shortcut(shortcut) is None


def test_indexed_shortcut_is_resolved_to_valid_executable(monkeypatch, tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    shortcut = tmp_path / "Meu App.lnk"
    shortcut.write_text("shortcut", encoding="utf-8")
    executable = tmp_path / "App Real.exe"
    executable.write_bytes(b"MZ")
    store.upsert(IndexRecord(name=shortcut.name, path=str(shortcut), record_type="application", validated_path=True))
    monkeypatch.setattr(app_lookup, "resolve_shortcut", lambda path: executable)

    results = search_indexed_applications("meu app", store=store)

    assert len(results) == 1
    assert results[0].path == executable.resolve()
    assert results[0].shortcut == shortcut.resolve()
