import threading
import time

import pytest

from automacoes.indexador import FileIndexer, OverlappingScanError, ScanJob, ScanJobState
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


def test_scan_job_has_unique_id_terminal_state_and_releases_registry(tmp_path):
    root = tmp_path / "selected"
    root.mkdir()
    (root / "file.txt").write_text("fixture", encoding="utf-8")
    indexer = FileIndexer(_store(tmp_path))
    completions = []

    job = indexer.start_background(
        root,
        ignored_path_parts=frozenset(),
        completion_callback=lambda completed: completions.append(completed.task_id),
    )
    other = indexer.start_background(tmp_path / "independent", ignored_path_parts=frozenset())
    job.join(timeout=5)
    other.join(timeout=5)

    assert job.task_id and other.task_id and job.task_id != other.task_id
    assert job.state == ScanJobState.COMPLETED
    assert job.done and other.done
    assert completions == [job.task_id]
    assert indexer.active_jobs == ()


def test_pending_job_can_be_cancelled_before_start_and_finalizes_once(tmp_path):
    root = tmp_path / "selected"
    root.mkdir()
    indexer = FileIndexer(_store(tmp_path))
    completed = []
    job = ScanJob(
        indexer,
        (str(root),),
        {"ignored_path_parts": frozenset()},
        completion_callback=lambda finished: completed.append(finished.task_id),
    )

    assert job.state == ScanJobState.PENDING
    assert job.cancel() is True
    assert job.state == ScanJobState.CANCELLING
    job.start().join(timeout=5)
    assert job.state == ScanJobState.CANCELLED
    assert completed == [job.task_id]
    with pytest.raises(RuntimeError, match="já foi iniciada"):
        job.start()


def test_cancel_during_scan_transitions_once_and_finishes_callback_once(tmp_path):
    root = tmp_path / "selected"
    root.mkdir()
    for number in range(20):
        (root / f"{number}.txt").write_text("fixture", encoding="utf-8")
    indexer = FileIndexer(_store(tmp_path))
    reached_callback = threading.Event()
    release_callback = threading.Event()
    completed = []

    def progress(_item):
        if not reached_callback.is_set():
            reached_callback.set()
            assert release_callback.wait(5)

    job = indexer.start_background(
        root,
        progress_callback=progress,
        completion_callback=lambda finished: completed.append(finished.task_id),
        ignored_path_parts=frozenset(),
    )
    assert reached_callback.wait(5)
    assert job.state == ScanJobState.RUNNING
    assert job.cancel() is True
    assert job.state == ScanJobState.CANCELLING
    assert job.cancel() is False
    release_callback.set()
    job.join(timeout=5)

    assert job.done
    assert job.state == ScanJobState.CANCELLED
    assert completed == [job.task_id]
    assert indexer.active_jobs == ()


def test_cancel_is_refused_after_commit_has_started(tmp_path, monkeypatch):
    root = tmp_path / "selected"
    root.mkdir()
    (root / "file.txt").write_text("fixture", encoding="utf-8")
    store = _store(tmp_path)
    indexer = FileIndexer(store)
    commit_reached = threading.Event()
    release_commit = threading.Event()
    original_transact = store.transact

    def wait_before_transaction(update):
        commit_reached.set()
        assert release_commit.wait(5)
        return original_transact(update)

    monkeypatch.setattr(store, "transact", wait_before_transaction)
    job = indexer.start_background(root, ignored_path_parts=frozenset())
    assert commit_reached.wait(5)

    assert job.cancel() is False
    release_commit.set()
    job.join(timeout=5)

    assert job.state == ScanJobState.COMPLETED
    assert any(item["name"] == "file.txt" for item in store.load()["files"])


def test_same_and_nested_roots_cannot_run_overlapping_jobs(tmp_path):
    root = tmp_path / "selected"
    nested = root / "nested"
    nested.mkdir(parents=True)
    (nested / "file.txt").write_text("fixture", encoding="utf-8")
    entered = threading.Event()
    release = threading.Event()

    def wait_at_progress(_item):
        if not entered.is_set():
            entered.set()
            assert release.wait(5)

    indexer = FileIndexer(_store(tmp_path))
    job = indexer.start_background(
        root,
        progress_callback=wait_at_progress,
        ignored_path_parts=frozenset(),
    )
    assert entered.wait(5)

    with pytest.raises(OverlappingScanError):
        indexer.start_background(root, ignored_path_parts=frozenset())
    with pytest.raises(OverlappingScanError):
        indexer.start_background(nested, ignored_path_parts=frozenset())

    release.set()
    job.join(timeout=5)
    assert job.state == ScanJobState.COMPLETED


def test_independent_roots_can_run_at_the_same_time(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "one.txt").write_text("one", encoding="utf-8")
    (second / "two.txt").write_text("two", encoding="utf-8")
    barrier = threading.Barrier(2)

    def wait_for_other_job(_item):
        barrier.wait(timeout=5)

    indexer = FileIndexer(_store(tmp_path))
    first_job = indexer.start_background(
        first,
        progress_callback=wait_for_other_job,
        ignored_path_parts=frozenset(),
    )
    second_job = indexer.start_background(
        second,
        progress_callback=wait_for_other_job,
        ignored_path_parts=frozenset(),
    )
    first_job.join(timeout=10)
    second_job.join(timeout=10)

    assert first_job.state == ScanJobState.COMPLETED
    assert second_job.state == ScanJobState.COMPLETED
    assert {item["name"] for item in indexer.store.load()["files"]} == {"one.txt", "two.txt"}
    assert indexer.active_jobs == ()


def test_exception_marks_job_failed_releases_registry_and_calls_completion_once(tmp_path, monkeypatch):
    indexer = FileIndexer(_store(tmp_path))
    completion_states = []
    monkeypatch.setattr(indexer, "scan", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("scan failed")))

    job = indexer.start_background(
        tmp_path / "selected",
        ignored_path_parts=frozenset(),
        completion_callback=lambda finished: completion_states.append(finished.state),
    )
    job.join(timeout=5)
    job._finish(ScanJobState.FAILED)  # repeated finalization must be inert

    assert job.done
    assert job.state == ScanJobState.FAILED
    assert isinstance(job.error, OSError)
    assert completion_states == [ScanJobState.FAILED]
    assert indexer.active_jobs == ()


def test_completion_callback_exception_does_not_change_terminal_state(tmp_path):
    root = tmp_path / "selected"
    root.mkdir()
    (root / "file.txt").write_text("fixture", encoding="utf-8")
    indexer = FileIndexer(_store(tmp_path))
    calls = []

    def callback(job):
        calls.append(job.task_id)
        raise RuntimeError("completion observer failed")

    job = indexer.start_background(root, completion_callback=callback, ignored_path_parts=frozenset())
    job.join(timeout=5)

    assert job.state == ScanJobState.COMPLETED
    assert calls == [job.task_id]
    assert indexer.active_jobs == ()

