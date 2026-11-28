import threading
import time

from automacoes.indexador import FileIndexer
from automacoes.indice_store import IndexStore


def _store(tmp_path):
    return IndexStore(tmp_path / "memory" / "indice.json")


def test_scans_files_folders_and_categories_without_executing_them(tmp_path):
    root = tmp_path / "C"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "manual.pdf").write_text("pdf", encoding="utf-8")
    (root / "photo.png").write_bytes(b"image")
    (root / "game.exe").write_bytes(b"exe")

    data = FileIndexer(_store(tmp_path)).scan([root], ignored_path_parts=frozenset())

    assert {item["category"] for item in data["files"]} == {"document", "image"}
    assert data["applications"][0]["category"] == "application"
    assert any(item["name"] == "docs" for item in data["folders"])


def test_multiple_roots_and_duplicate_roots_are_supported(tmp_path):
    first, second = tmp_path / "C", tmp_path / "D"
    first.mkdir()
    second.mkdir()
    (first / "same.txt").write_text("1", encoding="utf-8")
    (second / "same.txt").write_text("2", encoding="utf-8")

    data = FileIndexer(_store(tmp_path)).scan([first, second, first], ignored_path_parts=frozenset())

    assert set(data["roots"]) == {str(first.resolve()), str(second.resolve())}
    assert len(data["files"]) == 2
    assert len({item["record_id"] for item in data["files"]}) == 2


def test_ignored_directories_are_not_indexed(tmp_path):
    root = tmp_path / "C"
    (root / ".git").mkdir(parents=True)
    (root / "cache").mkdir()
    (root / "Windows").mkdir()
    (root / "ok.txt").write_text("ok", encoding="utf-8")
    (root / ".git" / "secret.txt").write_text("secret", encoding="utf-8")
    (root / "cache" / "cached.txt").write_text("cache", encoding="utf-8")

    data = FileIndexer(_store(tmp_path)).scan([root], ignored_path_parts=frozenset())
    names = {item["name"] for bucket in ("files", "folders") for item in data[bucket]}

    assert names == {"ok.txt"}


def test_incremental_scan_marks_removed_files_without_duplicate_records(tmp_path):
    root = tmp_path / "C"
    root.mkdir()
    file_path = root / "note.txt"
    file_path.write_text("one", encoding="utf-8")
    indexer = FileIndexer(_store(tmp_path))
    first = indexer.scan([root], ignored_path_parts=frozenset())
    file_path.unlink()

    second = indexer.scan([root], incremental=True, ignored_path_parts=frozenset())

    assert len(second["files"]) == 1
    assert second["files"][0]["record_id"] == first["files"][0]["record_id"]
    assert second["files"][0]["exists"] is False


def test_progress_and_cancel_work_in_background(tmp_path):
    root = tmp_path / "C"
    root.mkdir()
    for number in range(30):
        (root / f"file-{number}.txt").write_text("x", encoding="utf-8")
    progress = []
    indexer = FileIndexer(_store(tmp_path))
    job = indexer.start_background(root, progress_callback=progress.append, ignored_path_parts=frozenset())
    job.join(timeout=5)

    assert job.done is True
    assert job.error is None
    assert progress
    assert progress[-1].processed >= 30


def test_background_job_can_be_cancelled_from_progress_callback(tmp_path):
    root = tmp_path / "C"
    root.mkdir()
    for number in range(200):
        (root / f"file-{number}.txt").write_text("x", encoding="utf-8")
    progress = []
    holder = {}

    def on_progress(item):
        progress.append(item)
        if item.processed >= 3 and "job" in holder:
            holder["job"].cancel()

    job = FileIndexer(_store(tmp_path)).start_background(
        root,
        progress_callback=on_progress,
        ignored_path_parts=frozenset(),
    )
    holder["job"] = job
    job.join(timeout=5)

    assert job.done is True
    assert job.error is None
    assert progress[-1].cancelled is True
    assert progress[-1].processed < 200


def test_permission_or_missing_root_is_recorded_individually(tmp_path):
    missing = tmp_path / "missing"
    data = FileIndexer(_store(tmp_path)).scan([missing], ignored_path_parts=frozenset())

    assert data["errors"]
    assert data["errors"][0]["path"] == str(missing.resolve())

