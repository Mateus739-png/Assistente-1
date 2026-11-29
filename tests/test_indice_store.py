import json
import multiprocessing
import os
from pathlib import Path
import threading
import time

import pytest

from automacoes.indice_store import (
    IndexRecord,
    IndexRecordValidationError,
    IndexStore,
    IndexStoreBusyError,
    IndexStoreLockError,
    IndexStoreRecoveryError,
    ConflictingIndexRecordError,
    InvalidIndexVersionError,
    UnsupportedIndexVersionError,
    empty_database,
    record_id_for,
)

CANONICAL_UUID = "12345678-1234-5678-1234-567812345678"


def _spawn_hold_index_lock(index_path, acquired_event, release_event):
    store = IndexStore(index_path, lock_timeout=10.0)
    with store._lock:
        acquired_event.set()
        if not release_event.wait(30):
            raise TimeoutError("parent did not release the test lock")


def _spawn_upsert(index_path, name, start_event, result_queue):
    try:
        if not start_event.wait(10):
            raise TimeoutError("start signal was not received")
        store = IndexStore(index_path, lock_timeout=10.0)
        path = Path(index_path).parent / name
        store.upsert(IndexRecord(name=name, path=str(path)))
        result_queue.put((name, "ok", ""))
    except BaseException as error:
        result_queue.put((name, "error", f"{type(error).__name__}: {error}"))
        raise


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
    data["files"][0]["custom_metadata"] = {"keep": True}
    store.save(data)
    refreshed = store.upsert(IndexRecord(name="projeto.txt", path=str(path), category="document"))
    assert len(refreshed["files"]) == 1
    assert refreshed["files"][0]["category"] == "document"
    assert refreshed["files"][0]["custom_metadata"] == {"keep": True}
    assert store.remove(record.record_id) is True
    assert store.load()["files"] == []
    assert store.remove(record.record_id) is False


def test_upsert_moves_record_id_from_old_bucket_and_keeps_only_one_copy(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    path = tmp_path / "tool.exe"
    old = IndexRecord(name=path.name, path=str(path), record_type="file")
    data = empty_database()
    old_data = old.to_dict()
    old_data["extra_metadata"] = {"source": "old-index"}
    data["files"] = [old_data]
    store.save(data)

    moved = IndexRecord(
        name=path.name,
        path=str(path),
        record_type="application",
        record_id=old.record_id,
    )
    result = store.upsert(moved)

    occurrences = [
        record
        for bucket in ("applications", "files", "folders")
        for record in result[bucket]
        if record["record_id"] == old.record_id
    ]
    assert result["files"] == []
    assert result["folders"] == []
    assert len(result["applications"]) == 1
    assert len(occurrences) == 1
    assert occurrences[0]["type"] == "application"
    assert occurrences[0]["extra_metadata"] == {"source": "old-index"}


def test_invalid_json_without_backup_is_not_silently_overwritten(tmp_path):
    path = tmp_path / "indice.json"
    path.write_text("não é json", encoding="utf-8")
    store = IndexStore(path)

    with pytest.raises(json.JSONDecodeError):
        store.load()


def test_legacy_record_without_optional_fields_loads_and_generates_id(tmp_path):
    record = IndexRecord.from_dict({"name": "legacy.txt", "path": str(tmp_path / "missing.txt"), "type": "file"})

    assert record.name == "legacy.txt"
    assert record.path == str((tmp_path / "missing.txt").absolute())
    assert record.original_name == "legacy.txt"
    assert record.extension == ""
    assert record.category == "other"
    assert record.size is None
    assert record.modified_at is None
    assert record.last_checked_at is None
    assert record.exists is True
    assert record.validated_path is False
    assert record.aliases == []
    assert record_id_for(record.path) == record.record_id


@pytest.mark.parametrize("size", [-1, True, False, 1.5, "4"])
def test_record_rejects_invalid_sizes(size, tmp_path):
    with pytest.raises(IndexRecordValidationError):
        IndexRecord(name="bad", path=str(tmp_path / "missing"), size=size)


@pytest.mark.parametrize("value", ["true", 1, 0, None])
def test_record_rejects_non_boolean_existence_flags(value, tmp_path):
    with pytest.raises(IndexRecordValidationError):
        IndexRecord(name="bad", path=str(tmp_path / "missing"), exists=value)


@pytest.mark.parametrize("aliases", ["one", ("one",), ["one", 2], [""]])
def test_record_rejects_invalid_alias_collections(aliases, tmp_path):
    with pytest.raises(IndexRecordValidationError):
        IndexRecord(name="bad", path=str(tmp_path / "missing"), aliases=aliases)


def test_record_rejects_unknown_types_invalid_timestamps_and_fields(tmp_path):
    path = str(tmp_path / "missing")
    for overrides in (
        {"record_type": "shortcut"},
        {"modified_at": 123},
        {"last_checked_at": []},
        {"validated_path": "yes"},
        {"extension": None},
        {"category": ""},
        {"record_id": "not-a-uuid"},
    ):
        with pytest.raises(IndexRecordValidationError):
            IndexRecord(name="bad", path=path, **overrides)


def test_name_path_and_record_type_are_validated_without_checking_path_existence(tmp_path):
    missing = tmp_path / "not-created.txt"
    assert IndexRecord(name="valid", path=str(missing)).path == str(missing.absolute())
    with pytest.raises(IndexRecordValidationError):
        IndexRecord(name="  ", path=str(missing))
    with pytest.raises(IndexRecordValidationError):
        IndexRecord(name="valid", path="")
    with pytest.raises(IndexRecordValidationError):
        IndexRecord(name="valid", path=str(missing), record_type=3)


def test_path_normalization_and_ids_are_stable_for_equivalent_paths(tmp_path):
    canonical = tmp_path / "target.txt"
    equivalent = tmp_path / "nested" / ".." / "target.txt"

    assert record_id_for(canonical) == record_id_for(equivalent)
    assert IndexRecord(name="target.txt", path=str(equivalent)).record_id == record_id_for(canonical)


def test_known_legacy_schema_migrates_in_memory_and_preserves_unknown_fields(tmp_path):
    path = tmp_path / "legacy.json"
    data = {
        "version": 0,
        "roots": [str(tmp_path / "selected")],
        "legacy_extension": {"keep": True},
        "files": [{
            "name": "old.txt",
            "path": str(tmp_path / "old.txt"),
            "type": "file",
            "legacy_record_tag": "preserve-me",
        }],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    store = IndexStore(path)

    loaded = store.load()

    assert loaded["version"] == 1
    assert loaded["legacy_extension"] == {"keep": True}
    assert loaded["files"][0]["legacy_record_tag"] == "preserve-me"
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 0


def test_normalization_rejects_invalid_database_fields_without_rewriting_source(tmp_path):
    path = tmp_path / "bad-index.json"
    data = empty_database()
    data["roots"] = "not-a-list"
    original = json.dumps(data).encode("utf-8")
    path.write_bytes(original)
    store = IndexStore(path)

    with pytest.raises(ValueError, match="roots"):
        store.load()
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "field,value",
    [
        ("last_scan", 123),
        ("roots", "not-a-list"),
        ("drives", {"letter": "E:"}),
        ("errors", ["unexpected"]),
        ("applications", {}),
        ("files", ["unexpected"]),
        ("folders", "not-a-list"),
    ],
)
def test_database_rejects_invalid_top_level_field_shapes(field, value):
    data = empty_database()
    data[field] = value

    with pytest.raises(ValueError):
        IndexStore._normalise_database(data)


def test_database_deduplicates_records_and_preserves_extension_fields(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    record = IndexRecord(name="one.txt", path=str(tmp_path / "one.txt")).to_dict()
    record["custom_metadata"] = {"source": "legacy"}
    data = empty_database()
    data["files"] = [record, dict(record)]
    data["custom_database_field"] = ["preserve"]

    normalized = store.save(data)

    assert len(normalized["files"]) == 1
    assert normalized["files"][0]["custom_metadata"] == {"source": "legacy"}
    assert normalized["custom_database_field"] == ["preserve"]

    updated = store.upsert(IndexRecord(name="one.txt", path=str(tmp_path / "one.txt"), category="document"))
    assert updated["files"][0]["custom_metadata"] == {"source": "legacy"}


def test_database_deduplicates_identical_records_and_merges_compatible_metadata(tmp_path):
    record = IndexRecord(name="same.txt", path=str(tmp_path / "same.txt"))
    first = record.to_dict()
    first["custom_metadata"] = {"origin": "old"}
    second = dict(record.to_dict(), size=12, aliases=["alternate name"])
    database = empty_database()
    database["files"] = [first, second]

    normalized = IndexStore._normalise_database(database)
    assert len(normalized["files"]) == 1
    assert normalized["files"][0]["size"] == 12
    assert normalized["files"][0]["aliases"] == ["alternate name"]
    assert normalized["files"][0]["custom_metadata"] == {"origin": "old"}

    identical = empty_database()
    identical["files"] = [record.to_dict(), dict(record.to_dict())]
    assert len(IndexStore._normalise_database(identical)["files"]) == 1


def test_conflicting_record_ids_raise_and_keep_original_json(tmp_path):
    path = tmp_path / "indice.json"
    store = IndexStore(path)
    first = IndexRecord(name="one.txt", path=str(tmp_path / "one.txt"))
    second = IndexRecord(
        name="different.txt",
        path=str(tmp_path / "different.txt"),
        record_id=first.record_id,
    )
    conflict = empty_database()
    conflict["files"] = [first.to_dict(), second.to_dict()]
    original = json.dumps(conflict).encode("utf-8")
    path.write_bytes(original)

    with pytest.raises(ConflictingIndexRecordError):
        store.load()
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "timestamp",
    [
        "2024-02-29T12:34:56Z",
        "2024-02-29T12:34:56+00:00",
        "2024-02-29",
    ],
)
def test_last_scan_accepts_valid_iso_8601_values(timestamp):
    database = empty_database()
    database["last_scan"] = timestamp
    assert IndexStore._normalise_database(database)["last_scan"] == timestamp


@pytest.mark.parametrize("timestamp", ["", "yesterday", "2024-02-30T12:00:00Z", 123])
def test_last_scan_rejects_malformed_values(timestamp):
    database = empty_database()
    database["last_scan"] = timestamp
    with pytest.raises(ValueError, match="last_scan"):
        IndexStore._normalise_database(database)


def test_last_scan_accepts_none():
    database = empty_database()
    database["last_scan"] = None
    assert IndexStore._normalise_database(database)["last_scan"] is None


def test_database_rejects_bucket_type_mismatch_and_invalid_drive_metadata():
    wrong_bucket = empty_database()
    wrong_bucket["folders"] = [IndexRecord(name="file.txt", path="file.txt").to_dict()]
    with pytest.raises(IndexRecordValidationError, match="bucket"):
        IndexStore._normalise_database(wrong_bucket)

    wrong_drive = empty_database()
    wrong_drive["drives"] = [{
        "letter": "E:", "drive_type": "removable", "available": "yes",
    }]
    with pytest.raises(ValueError, match="available"):
        IndexStore._normalise_database(wrong_drive)


def test_future_schema_is_never_replaced_by_backup_or_normalized(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    initial = empty_database()
    initial["files"] = [IndexRecord(name="keep.txt", path=str(tmp_path / "keep.txt")).to_dict()]
    store.save(initial)
    store.backup()
    future = empty_database()
    future["version"] = 77
    future["new_schema_field"] = {"preserve": True}
    original = json.dumps(future).encode("utf-8")
    store.path.write_bytes(original)

    with pytest.raises(UnsupportedIndexVersionError):
        store.load()
    with pytest.raises(UnsupportedIndexVersionError):
        store.save(future)

    assert store.path.read_bytes() == original
    assert json.loads(store.backup_path.read_text(encoding="utf-8"))["files"][0]["name"] == "keep.txt"


def test_invalid_schema_version_is_controlled_and_preserves_primary(tmp_path):
    path = tmp_path / "indice.json"
    data = empty_database()
    data["version"] = "1"
    original = json.dumps(data).encode("utf-8")
    path.write_bytes(original)

    with pytest.raises(InvalidIndexVersionError):
        IndexStore(path).load()
    assert path.read_bytes() == original


def test_record_validation_error_does_not_replace_primary_from_backup(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    valid = empty_database()
    valid["files"] = [IndexRecord(name="valid.txt", path=str(tmp_path / "valid.txt")).to_dict()]
    store.save(valid)
    store.backup()
    invalid = empty_database()
    invalid["files"] = [{"name": "invalid.txt", "path": str(tmp_path / "invalid.txt"), "size": True}]
    original = json.dumps(invalid).encode("utf-8")
    store.path.write_bytes(original)

    with pytest.raises(IndexRecordValidationError):
        store.load()
    assert store.path.read_bytes() == original
    assert json.loads(store.backup_path.read_text(encoding="utf-8"))["files"][0]["name"] == "valid.txt"


def test_read_permission_failure_does_not_return_empty_or_restore_backup(tmp_path, monkeypatch):
    path = tmp_path / "indice.json"
    store = IndexStore(path)
    data = empty_database()
    data["files"] = [IndexRecord(name="keep.txt", path=str(tmp_path / "keep.txt")).to_dict()]
    store.save(data)
    store.backup()
    original = path.read_bytes()
    real_open = Path.open

    def blocked_open(self, *args, **kwargs):
        if self == path:
            raise PermissionError("simulated read denial")
        return real_open(self, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "open", blocked_open)
        with pytest.raises(PermissionError, match="simulated read denial"):
            store.load()

    assert path.read_bytes() == original


def test_failed_atomic_write_does_not_replace_existing_index(tmp_path, monkeypatch):
    path = tmp_path / "indice.json"
    store = IndexStore(path)
    previous = empty_database()
    previous["roots"] = [str(tmp_path / "old")]
    store.save(previous)
    original = path.read_bytes()
    changed = empty_database()
    changed["roots"] = [str(tmp_path / "new")]
    monkeypatch.setattr(store, "_atomic_write", lambda _data: (_ for _ in ()).throw(OSError("disk full")))

    with pytest.raises(OSError, match="disk full"):
        store.save(changed)
    assert path.read_bytes() == original


def test_drive_updates_and_root_merges_preserve_existing_records(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    file_path = tmp_path / "existing.txt"
    store.upsert(IndexRecord(name=file_path.name, path=str(file_path)))
    root_one = tmp_path / "root-one"
    equivalent_root = tmp_path / "root-two" / ".." / "root-one"
    store.merge_roots([root_one, equivalent_root])
    store.update_drives([{
        "letter": "e:\\\\",
        "label": "USB",
        "drive_type": "removable",
        "available": True,
        "total_bytes": 100,
        "free_bytes": 50,
        "filesystem": "NTFS",
    }])

    data = store.load()
    assert data["roots"] == [str(root_one.absolute())]
    assert len(data["drives"]) == 1
    assert data["drives"][0]["letter"] == "E:"
    assert len(data["files"]) == 1
    assert data["files"][0]["name"] == "existing.txt"


def test_backup_replaces_corrupt_backup_from_valid_primary(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    data = empty_database()
    data["roots"] = [str(tmp_path / "root")]
    store.save(data)
    store.backup_path.write_text("{corrupt backup", encoding="utf-8")

    result = store.backup()

    assert result == store.backup_path
    assert json.loads(store.backup_path.read_text(encoding="utf-8"))["roots"] == data["roots"]
    assert not list(tmp_path.glob("*.tmp"))


def test_save_with_corrupt_primary_preserves_valid_backup(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    initial = empty_database()
    initial["roots"] = [str(tmp_path / "saved-root")]
    store.save(initial)
    store.backup()
    original_backup = store.backup_path.read_bytes()
    store.path.write_text("{broken primary", encoding="utf-8")
    changed = empty_database()
    changed["roots"] = [str(tmp_path / "new-root")]

    result = store.save(changed)

    assert result["roots"] == changed["roots"]
    assert json.loads(store.path.read_text(encoding="utf-8"))["roots"] == changed["roots"]
    assert store.backup_path.read_bytes() == original_backup


def test_save_with_both_invalid_files_does_not_overwrite_either(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    store.path.write_text("{broken primary", encoding="utf-8")
    store.backup_path.write_text("{broken backup", encoding="utf-8")
    original_primary = store.path.read_bytes()
    original_backup = store.backup_path.read_bytes()

    with pytest.raises(IndexStoreRecoveryError, match="invalidos"):
        store.save(empty_database())

    assert store.path.read_bytes() == original_primary
    assert store.backup_path.read_bytes() == original_backup


def test_backup_with_invalid_primary_preserves_existing_backup(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    store.save(empty_database())
    store.backup()
    original_backup = store.backup_path.read_bytes()
    store.path.write_text("{broken primary", encoding="utf-8")
    original_primary = store.path.read_bytes()

    with pytest.raises(json.JSONDecodeError):
        store.backup()

    assert store.path.read_bytes() == original_primary
    assert store.backup_path.read_bytes() == original_backup


def test_recover_keeps_valid_backup_and_restores_primary_atomically(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    data = empty_database()
    data["roots"] = [str(tmp_path / "stable")]
    store.save(data)
    store.backup()
    original_backup = store.backup_path.read_bytes()
    store.path.write_text("{broken primary", encoding="utf-8")

    recovered = store.recover()

    assert recovered["roots"] == data["roots"]
    assert json.loads(store.path.read_text(encoding="utf-8"))["roots"] == data["roots"]
    assert store.backup_path.read_bytes() == original_backup


def test_recover_with_corrupt_backup_does_not_modify_primary(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    store.path.write_text("{broken primary", encoding="utf-8")
    store.backup_path.write_text("{broken backup", encoding="utf-8")
    original_primary = store.path.read_bytes()
    original_backup = store.backup_path.read_bytes()

    with pytest.raises(json.JSONDecodeError):
        store.recover()

    assert store.path.read_bytes() == original_primary
    assert store.backup_path.read_bytes() == original_backup


def test_recovery_atomic_write_failure_preserves_both_original_files(tmp_path, monkeypatch):
    store = IndexStore(tmp_path / "indice.json")
    data = empty_database()
    data["roots"] = [str(tmp_path / "recoverable")]
    store.save(data)
    store.backup()
    store.path.write_text("{broken primary", encoding="utf-8")
    original_primary = store.path.read_bytes()
    original_backup = store.backup_path.read_bytes()
    monkeypatch.setattr(
        store,
        "_atomic_write",
        lambda _data: (_ for _ in ()).throw(OSError("simulated write failure")),
    )

    with pytest.raises(OSError, match="simulated write failure"):
        store.recover()

    assert store.path.read_bytes() == original_primary
    assert store.backup_path.read_bytes() == original_backup


def test_atomic_write_replacement_failure_preserves_destination_and_cleans_temp(tmp_path, monkeypatch):
    store = IndexStore(tmp_path / "indice.json")
    original = empty_database()
    original["roots"] = [str(tmp_path / "original")]
    store.save(original)
    original_bytes = store.path.read_bytes()
    replacement = empty_database()
    replacement["roots"] = [str(tmp_path / "replacement")]
    real_replace = os.replace

    def fail_destination(source, destination):
        if Path(destination) == store.path:
            raise PermissionError("simulated replace denial")
        return real_replace(source, destination)

    monkeypatch.setattr(os, "replace", fail_destination)

    with pytest.raises(PermissionError, match="simulated replace denial"):
        store._atomic_write(replacement)

    assert store.path.read_bytes() == original_bytes
    assert not list(tmp_path.glob("*.tmp"))


def test_backup_replacement_failure_preserves_previous_backup_and_cleans_temp(tmp_path, monkeypatch):
    store = IndexStore(tmp_path / "indice.json")
    first = empty_database()
    first["roots"] = [str(tmp_path / "first")]
    store.save(first)
    store.backup()
    original_backup = store.backup_path.read_bytes()
    second = empty_database()
    second["roots"] = [str(tmp_path / "second")]
    store._atomic_write(second)
    real_replace = os.replace

    def fail_backup(source, destination):
        if Path(destination) == store.backup_path:
            raise OSError("simulated backup replace failure")
        return real_replace(source, destination)

    monkeypatch.setattr(os, "replace", fail_backup)

    with pytest.raises(OSError, match="simulated backup replace failure"):
        store.backup()

    assert store.backup_path.read_bytes() == original_backup
    assert not list(tmp_path.glob("*.tmp"))


def test_backup_read_permission_failure_preserves_backup(tmp_path, monkeypatch):
    store = IndexStore(tmp_path / "indice.json")
    store.save(empty_database())
    store.backup()
    original_backup = store.backup_path.read_bytes()
    real_open = Path.open

    def denied_open(path, *args, **kwargs):
        if path == store.path:
            raise PermissionError("simulated read denial")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", denied_open)

    with pytest.raises(PermissionError, match="simulated read denial"):
        store.backup()

    assert store.backup_path.read_bytes() == original_backup


def test_recover_refuses_to_replace_future_schema_primary(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    store.save(empty_database())
    store.backup()
    future = empty_database()
    future["version"] = 88
    store.path.write_text(json.dumps(future), encoding="utf-8")
    original_primary = store.path.read_bytes()
    original_backup = store.backup_path.read_bytes()

    with pytest.raises(UnsupportedIndexVersionError):
        store.recover()

    assert store.path.read_bytes() == original_primary
    assert store.backup_path.read_bytes() == original_backup


def test_recover_preserves_unknown_database_and_record_fields(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    record = IndexRecord(name="extra.txt", path=str(tmp_path / "extra.txt")).to_dict()
    record["custom_record_data"] = {"keep": [1, 2]}
    source = empty_database()
    source["roots"] = [str(tmp_path / "old-root")]
    source["custom_database_data"] = {"retain": True}
    source["files"] = [record]
    store.save(source)
    store.backup()
    changed = empty_database()
    changed["roots"] = [str(tmp_path / "new-root")]
    store._atomic_write(changed)

    recovered = store.recover()

    assert recovered["roots"] == source["roots"]
    assert recovered["custom_database_data"] == {"retain": True}
    assert recovered["files"][0]["custom_record_data"] == {"keep": [1, 2]}


def test_repeated_save_recover_save_keeps_backup_and_valid_database(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    first = empty_database()
    first["roots"] = [str(tmp_path / "first")]
    store.save(first)
    store.backup()
    store.path.write_text("{broken", encoding="utf-8")
    assert store.load()["roots"] == first["roots"]
    saved = store.load()
    saved["roots"] = [str(tmp_path / "second")]
    store.save(saved)
    store.recover()

    assert store.load()["roots"] == first["roots"]
    assert store.backup_path.exists()
    assert not list(tmp_path.glob("*.tmp"))


def test_unchanged_save_does_not_rewrite_existing_backup(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    store.save(empty_database())
    store.backup()
    before = store.backup_path.read_bytes()
    backup_mtime = store.backup_path.stat().st_mtime_ns
    existing = store.load()

    store.save(existing)

    assert store.backup_path.read_bytes() == before
    assert store.backup_path.stat().st_mtime_ns == backup_mtime
    assert not list(tmp_path.glob("*.tmp"))


def test_recover_can_restore_backup_when_primary_fails_schema_validation(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    valid = empty_database()
    valid["roots"] = [str(tmp_path / "valid-root")]
    store.save(valid)
    store.backup()
    invalid = empty_database()
    invalid["files"] = [{"name": "bad.txt", "path": str(tmp_path / "bad.txt"), "size": True}]
    store.path.write_text(json.dumps(invalid), encoding="utf-8")

    recovered = store.recover()

    assert recovered["roots"] == valid["roots"]
    assert store.load(recover=False)["roots"] == valid["roots"]
    assert json.loads(store.backup_path.read_text(encoding="utf-8"))["roots"] == valid["roots"]


def test_future_schema_backup_is_not_replaced_by_save_or_backup(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    initial = empty_database()
    initial["roots"] = [str(tmp_path / "current")]
    store.save(initial)
    future = empty_database()
    future["version"] = 88
    future["future_field"] = {"keep": True}
    store.backup_path.write_text(json.dumps(future), encoding="utf-8")
    original_primary = store.path.read_bytes()
    original_backup = store.backup_path.read_bytes()

    with pytest.raises(UnsupportedIndexVersionError):
        store.backup()
    changed = empty_database()
    changed["roots"] = [str(tmp_path / "changed")]
    with pytest.raises(UnsupportedIndexVersionError):
        store.save(changed)

    assert store.path.read_bytes() == original_primary
    assert store.backup_path.read_bytes() == original_backup


def test_unchanged_save_repairs_corrupt_backup_without_rewriting_primary(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    store.save(empty_database())
    current = store.load()
    original_primary = store.path.read_bytes()
    store.backup_path.write_text("{broken backup", encoding="utf-8")

    store.save(current)

    assert store.path.read_bytes() == original_primary
    assert json.loads(store.backup_path.read_text(encoding="utf-8"))["version"] == 1
    assert not list(tmp_path.glob("*.tmp"))


def test_unchanged_save_without_backup_does_not_create_one(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    store.save(empty_database())
    current = store.load()

    store.save(current)

    assert not store.backup_path.exists()


def test_atomic_write_serialization_failure_cleans_temp_and_preserves_primary(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    store.save(empty_database())
    original_primary = store.path.read_bytes()
    invalid_json_value = empty_database()
    invalid_json_value["extension"] = object()

    with pytest.raises(TypeError):
        store._atomic_write(invalid_json_value)

    assert store.path.read_bytes() == original_primary
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize(
    "raw_uuid",
    [
        CANONICAL_UUID,
        CANONICAL_UUID.upper(),
        "{" + CANONICAL_UUID + "}",
        CANONICAL_UUID.replace("-", ""),
        "urn:uuid:" + CANONICAL_UUID,
    ],
)
def test_record_id_is_stored_in_canonical_uuid_format(raw_uuid, tmp_path):
    record = IndexRecord(
        name="item.txt",
        path=str(tmp_path / "item.txt"),
        record_id=raw_uuid,
    )

    assert record.record_id == CANONICAL_UUID


def test_equivalent_uuid_representations_normalize_to_the_same_id(tmp_path):
    first = IndexRecord(
        name="first.txt",
        path=str(tmp_path / "first.txt"),
        record_id=CANONICAL_UUID,
    )
    second = IndexRecord(
        name="second.txt",
        path=str(tmp_path / "second.txt"),
        record_id="{" + CANONICAL_UUID.upper() + "}",
    )

    assert first.record_id == second.record_id == CANONICAL_UUID


def test_database_deduplicates_equivalent_uuid_representations(tmp_path):
    record = IndexRecord(name="same.txt", path=str(tmp_path / "same.txt"), record_id=CANONICAL_UUID)
    first = record.to_dict()
    second = dict(record.to_dict(), aliases=["alternate"])
    second["record_id"] = "urn:uuid:" + CANONICAL_UUID.upper()
    database = empty_database()
    database["files"] = [first, second]

    normalized = IndexStore._normalise_database(database)

    assert len(normalized["files"]) == 1
    assert normalized["files"][0]["record_id"] == CANONICAL_UUID
    assert normalized["files"][0]["aliases"] == ["alternate"]


def test_upsert_and_remove_accept_equivalent_uuid_representations(tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    path = tmp_path / "item.txt"
    first = IndexRecord(name=path.name, path=str(path), record_id=CANONICAL_UUID)
    store.upsert(first)

    updated = IndexRecord(
        name=path.name,
        path=str(path),
        category="document",
        record_id="urn:uuid:" + CANONICAL_UUID,
    )
    result = store.upsert(updated)

    assert len(result["files"]) == 1
    assert result["files"][0]["record_id"] == CANONICAL_UUID
    assert result["files"][0]["category"] == "document"
    assert store.remove("{" + CANONICAL_UUID.upper() + "}") is True
    assert store.load()["files"] == []


def test_equivalent_uuid_records_with_conflicting_identity_still_raise(tmp_path):
    first = IndexRecord(
        name="first.txt",
        path=str(tmp_path / "first.txt"),
        record_id=CANONICAL_UUID,
    ).to_dict()
    second = IndexRecord(
        name="second.txt",
        path=str(tmp_path / "second.txt"),
        record_id=CANONICAL_UUID,
    ).to_dict()
    second["record_id"] = "urn:uuid:" + CANONICAL_UUID
    database = empty_database()
    database["files"] = [first, second]

    with pytest.raises(ConflictingIndexRecordError):
        IndexStore._normalise_database(database)


def test_two_indexstore_instances_share_thread_lock_and_preserve_writes(tmp_path):
    path = tmp_path / "shared-index.json"
    first = IndexStore(path, lock_timeout=2.0)
    second = IndexStore(path, lock_timeout=2.0)
    first.save(empty_database())
    assert first._lock._state is second._lock._state

    barrier = threading.Barrier(3)
    errors = []

    def write_record(store, name):
        try:
            barrier.wait(timeout=3)
            store.upsert(IndexRecord(name=name, path=str(tmp_path / name)))
        except BaseException as error:
            errors.append(error)

    threads = [
        threading.Thread(target=write_record, args=(first, "first.txt"), daemon=True),
        threading.Thread(target=write_record, args=(second, "second.txt"), daemon=True),
    ]
    for thread in threads:
        thread.start()
    barrier.wait(timeout=3)
    for thread in threads:
        thread.join(timeout=5)

    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    records = first.load()["files"]
    assert {record["name"] for record in records} == {"first.txt", "second.txt"}
    assert first.lock_path.exists()


def test_two_threads_observe_timeout_and_lock_is_released(tmp_path):
    path = tmp_path / "thread-timeout.json"
    first = IndexStore(path, lock_timeout=2.0)
    second = IndexStore(path, lock_timeout=0.1)
    first.save(empty_database())
    outcome = []

    def try_load():
        try:
            second.load()
            outcome.append("loaded")
        except Exception as error:
            outcome.append(error)

    with first._lock:
        worker = threading.Thread(target=try_load, daemon=True)
        worker.start()
        worker.join(timeout=2)
        assert not worker.is_alive()

    assert len(outcome) == 1
    assert isinstance(outcome[0], IndexStoreBusyError)
    assert second.load()["version"] == 1


def test_two_spawn_processes_write_without_lost_records_and_keep_backup_valid(tmp_path):
    path = tmp_path / "process-writes.json"
    store = IndexStore(path, lock_timeout=5.0)
    store.save(empty_database())
    context = multiprocessing.get_context("spawn")
    start_event = context.Event()
    result_queue = context.Queue()
    processes = [
        context.Process(target=_spawn_upsert, args=(str(path), name, start_event, result_queue))
        for name in ("alpha.txt", "beta.txt")
    ]
    try:
        for process in processes:
            process.start()
        start_event.set()
        for process in processes:
            process.join(timeout=20)
        assert all(not process.is_alive() for process in processes)
        assert all(process.exitcode == 0 for process in processes)
        results = [result_queue.get(timeout=3) for _ in processes]
        assert all(status == "ok" for _, status, _ in results)
        assert {record["name"] for record in store.load()["files"]} == {"alpha.txt", "beta.txt"}
        assert store._read_validated_database(store.backup_path)["version"] == 1
        assert store._read_validated_database(store.path)["version"] == 1
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        result_queue.close()
        result_queue.join_thread()


def test_process_holding_lock_causes_configured_timeout_then_access_recovers(tmp_path):
    path = tmp_path / "process-timeout.json"
    store = IndexStore(path, lock_timeout=0.2)
    store.save(empty_database())
    original_primary = store.path.read_bytes()
    candidate = empty_database()
    candidate["roots"] = [str(tmp_path / "must-not-be-written")]
    context = multiprocessing.get_context("spawn")
    acquired = context.Event()
    release = context.Event()
    process = context.Process(target=_spawn_hold_index_lock, args=(str(path), acquired, release))
    process.start()
    try:
        assert acquired.wait(timeout=10)
        with pytest.raises(IndexStoreBusyError, match="Indice ocupado"):
            store.load()
        with pytest.raises(IndexStoreBusyError, match="Indice ocupado"):
            store.save(candidate)
        assert store.path.read_bytes() == original_primary
        assert not store.backup_path.exists()
    finally:
        release.set()
        process.join(timeout=10)
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)

    assert process.exitcode == 0
    assert store.load()["version"] == 1


def test_process_termination_releases_lockfile_region(tmp_path):
    path = tmp_path / "process-termination.json"
    store = IndexStore(path, lock_timeout=0.2)
    store.save(empty_database())
    context = multiprocessing.get_context("spawn")
    acquired = context.Event()
    release = context.Event()
    process = context.Process(target=_spawn_hold_index_lock, args=(str(path), acquired, release))
    process.start()
    assert acquired.wait(timeout=10)
    process.terminate()
    process.join(timeout=10)
    assert process.exitcode is not None

    deadline = time.monotonic() + 5
    while True:
        try:
            result = store.load()
            break
        except IndexStoreBusyError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)

    assert result["version"] == 1
    assert store.lock_path.exists()


def test_exception_releases_thread_and_process_locks(tmp_path):
    path = tmp_path / "exception-release.json"
    first = IndexStore(path)
    second = IndexStore(path)
    first.save(empty_database())

    with pytest.raises(RuntimeError, match="simulated operation failure"):
        with first._lock:
            raise RuntimeError("simulated operation failure")

    assert second.load()["version"] == 1


def test_nested_store_mutations_are_reentrant(tmp_path):
    store = IndexStore(tmp_path / "reentrant.json", lock_timeout=0.5)
    record = IndexRecord(name="nested.txt", path=str(tmp_path / "nested.txt"))

    store.upsert(record)
    store.update_drives([{
        "letter": "E:",
        "label": "USB",
        "drive_type": "removable",
        "available": True,
        "total_bytes": 100,
        "free_bytes": 50,
        "filesystem": "NTFS",
    }])
    store.merge_roots([tmp_path / "root"])

    data = store.load()
    assert len(data["files"]) == 1
    assert data["drives"][0]["letter"] == "E:"
    assert data["roots"] == [str((tmp_path / "root").absolute())]


def test_lock_file_open_failure_is_reported_without_writing_index(tmp_path, monkeypatch):
    store = IndexStore(tmp_path / "lock-open-failure.json")
    original_open = Path.open

    def fail_lock_open(path, *args, **kwargs):
        if path == store.lock_path:
            raise PermissionError("simulated lock file access denial")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_lock_open)

    with pytest.raises(IndexStoreLockError, match="arquivo de lock"):
        store.load()

    assert not store.path.exists()
    assert not store.backup_path.exists()

