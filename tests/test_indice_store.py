import json
from pathlib import Path

import pytest

from automacoes.indice_store import IndexRecord, IndexStore, empty_database, record_id_for


def test_new_store_has_separate_empty_schema(tmp_path):
    store = IndexStore(tmp_path / "memoria" / "indice_arquivos.json")

    data = store.load()

    assert data["version"] == 1
    assert data["applications"] == []
    assert data["files"] == []
    assert data["folders"] == []
    assert not store.path.exists()


def test_record_ids_are_stable_and_unique_by_type(tmp_path):
    path = tmp_path / "Spotify.exe"

    assert record_id_for(path) == record_id_for(path)
    assert record_id_for(path, "file") != record_id_for(path, "application")
    assert IndexRecord(name="Spotify.exe", path=str(path)).record_id


def test_save_is_atomic_and_creates_backup_on_second_save(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    first = empty_database()
    first["roots"] = ["C:\\"]
    store.save(first)

    second = empty_database()
    second["roots"] = ["C:\\", "D:\\"]
    store.save(second)

    assert store.load()["roots"] == ["C:\\", "D:\\"]
    assert store.backup_path.exists()
    assert json.loads(store.backup_path.read_text(encoding="utf-8"))["roots"] == ["C:\\"]
    assert not list(tmp_path.glob("*.tmp"))


def test_corrupt_primary_is_recovered_from_backup(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    data = empty_database()
    data["roots"] = ["E:\\"]
    store.save(data)
    store.backup()
    store.path.write_text("{ arquivo inválido", encoding="utf-8")

    recovered = store.load()

    assert recovered["roots"] == ["E:\\"]
    assert json.loads(store.path.read_text(encoding="utf-8"))["roots"] == ["E:\\"]


def test_upsert_deduplicates_by_record_id_and_remove(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    path = tmp_path / "projeto.txt"
    record = IndexRecord(name="projeto.txt", path=str(path), category="document")
    store.upsert(record)
    updated = IndexRecord(name="projeto.txt", path=str(path), category="text")
    store.upsert(updated)

    data = store.load()
    assert len(data["files"]) == 1
    assert data["files"][0]["category"] == "text"
    assert store.remove(record.record_id) is True
    assert store.load()["files"] == []
    assert store.remove(record.record_id) is False


def test_invalid_json_without_backup_is_not_silently_overwritten(tmp_path):
    path = tmp_path / "indice.json"
    path.write_text("não é json", encoding="utf-8")
    store = IndexStore(path)

    with pytest.raises(json.JSONDecodeError):
        store.load()

