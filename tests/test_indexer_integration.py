import multiprocessing
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from automacoes.file_context import FileSearchContext
from automacoes.file_search import FileSearchEngine
from automacoes.indexador import FileIndexer, ScanProgress
from automacoes.indice_store import IndexRecord, IndexStore
from automacoes.intents import interpret
from automacoes import local_executor


def _spawn_index_mutation(index_path, operation, record_id, start_event, done_event, result_queue):
    """Perform a real IndexStore mutation from a spawn-compatible process."""
    try:
        if not start_event.wait(15):
            raise TimeoutError("scan did not reach the concurrent mutation point")
        store = IndexStore(index_path, lock_timeout=10)
        if operation == "add":
            path = Path(index_path).parent / "concurrent-added.txt"
            store.upsert(IndexRecord(name=path.name, path=str(path)))
        elif operation == "remove":
            if not store.remove(record_id):
                raise AssertionError("concurrent remove did not find its record")
        elif operation == "update":
            database = store.load()
            raw = next(
                item
                for bucket in ("applications", "files", "folders")
                for item in database[bucket]
                if item["record_id"] == record_id
            )
            updated = IndexRecord.from_dict(raw)
            updated.aliases.append("concurrent-alias")
            store.upsert(updated)
        else:
            raise AssertionError(f"unknown operation: {operation}")
        result_queue.put(("ok", operation))
    except BaseException as error:
        result_queue.put(("error", f"{type(error).__name__}: {error}"))
        raise
    finally:
        done_event.set()


def _interface(indexer):
    from interface import JarvisInterface

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.perfil_atual = "Privado"
    ui.file_indexer = indexer
    ui._index_job = None
    ui._index_jobs = {}
    ui._closing = False
    ui._close_deadline = None
    ui._index_progress_lock = threading.Lock()
    ui._index_progress_latest = None
    ui._index_progress_by_job = {}
    ui._index_completion_by_job = {}
    ui._index_poll_scheduled = False
    ui.root = SimpleNamespace(after=Mock(), destroy=Mock())
    ui.botao_indexar = Mock()
    ui.botao_cancelar_indexacao = Mock()
    ui.indexacao_status = Mock()
    return ui


def test_cancelled_incremental_scan_keeps_unseen_records_valid(tmp_path):
    root = tmp_path / "selected"
    root.mkdir()
    file_path = root / "saved.txt"
    file_path.write_text("existing entry", encoding="utf-8")
    store = IndexStore(tmp_path / "index.json")
    indexer = FileIndexer(store)
    indexer.scan([root], ignored_path_parts=frozenset())
    file_path.unlink()
    cancel = threading.Event()
    cancel.set()

    data = indexer.scan([root], cancel_event=cancel, ignored_path_parts=frozenset())
    record = next(item for item in data["files"] if item["name"] == "saved.txt")

    assert record["exists"] is True
    assert record["validated_path"] is True
    assert store.load()["files"][0]["exists"] is True


def test_permission_error_preserves_previous_index_records(tmp_path, monkeypatch):
    root = tmp_path / "selected"
    root.mkdir()
    file_path = root / "saved.txt"
    file_path.write_text("existing entry", encoding="utf-8")
    store = IndexStore(tmp_path / "index.json")
    indexer = FileIndexer(store)
    indexer.scan([root], ignored_path_parts=frozenset())
    file_path.unlink()
    real_scandir = local_executor.os.scandir

    def deny_selected_root(path):
        if str(path) == str(root.resolve()):
            raise PermissionError("simulated permission denial")
        return real_scandir(path)

    monkeypatch.setattr("automacoes.indexador.os.scandir", deny_selected_root)
    data = indexer.scan([root], ignored_path_parts=frozenset())
    record = next(item for item in data["files"] if item["name"] == "saved.txt")

    assert data["errors"]
    assert record["exists"] is True
    assert record["validated_path"] is True


def test_unavailable_root_does_not_mark_old_records_missing(tmp_path):
    root = tmp_path / "selected"
    root.mkdir()
    file_path = root / "saved.txt"
    file_path.write_text("existing entry", encoding="utf-8")
    store = IndexStore(tmp_path / "index.json")
    indexer = FileIndexer(store)
    indexer.scan([root], ignored_path_parts=frozenset())
    moved = tmp_path / "temporarily-unavailable"
    root.rename(moved)

    data = indexer.scan([root], ignored_path_parts=frozenset())
    record = next(item for item in data["files"] if item["name"] == "saved.txt")

    assert data["errors"]
    assert record["exists"] is True
    assert record["validated_path"] is True


def test_failed_atomic_save_keeps_the_previous_index_readable(tmp_path, monkeypatch):
    root = tmp_path / "selected"
    root.mkdir()
    existing = root / "saved.txt"
    existing.write_text("existing", encoding="utf-8")
    store = IndexStore(tmp_path / "index.json")
    indexer = FileIndexer(store)
    before = indexer.scan([root], ignored_path_parts=frozenset())
    (root / "new.txt").write_text("new", encoding="utf-8")
    monkeypatch.setattr(store, "_atomic_write", Mock(side_effect=OSError("simulated disk full")))

    with pytest.raises(OSError, match="disk full"):
        indexer.scan([root], ignored_path_parts=frozenset())

    assert store.load() == before
    assert store._read_validated_database(store.path) == before
    assert store._read_validated_database(store.backup_path) == before


@pytest.mark.parametrize("operation", ["add", "remove", "update"])
def test_scan_commit_preserves_concurrent_process_mutations(tmp_path, monkeypatch, operation):
    context = multiprocessing.get_context("spawn")
    root = tmp_path / "selected"
    root.mkdir()
    target = root / "during-scan.txt"
    target.write_text("fixture", encoding="utf-8")
    store = IndexStore(tmp_path / "index.json", lock_timeout=10)
    indexer = FileIndexer(store)
    initial = indexer.scan([root], ignored_path_parts=frozenset())
    original_record = initial["files"][0]

    start_event = context.Event()
    done_event = context.Event()
    result_queue = context.Queue()
    process = context.Process(
        target=_spawn_index_mutation,
        args=(str(store.path), operation, original_record["record_id"], start_event, done_event, result_queue),
    )
    process.start()
    original_record_for = FileIndexer._record_for
    triggered = False

    def pause_until_concurrent_write(path, record_type):
        nonlocal triggered
        if not triggered:
            triggered = True
            start_event.set()
            if not done_event.wait(20):
                raise TimeoutError("concurrent process did not finish its mutation")
        return original_record_for(path, record_type)

    monkeypatch.setattr(FileIndexer, "_record_for", staticmethod(pause_until_concurrent_write))
    try:
        result = indexer.scan([root], ignored_path_parts=frozenset())
        status = result_queue.get(timeout=10)
        process.join(timeout=10)
        assert status == ("ok", operation)
        assert process.exitcode == 0
    finally:
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)

    records = {item["record_id"]: item for item in result["files"]}
    if operation == "add":
        assert any(item["name"] == "concurrent-added.txt" for item in records.values())
        assert any(item["name"] == "during-scan.txt" for item in records.values())
    elif operation == "remove":
        assert original_record["record_id"] not in records
    else:
        assert "concurrent-alias" in records[original_record["record_id"]]["aliases"]


def test_simultaneous_scans_of_different_roots_merge_without_lost_updates(tmp_path, monkeypatch):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "one.txt").write_text("one", encoding="utf-8")
    (second / "two.txt").write_text("two", encoding="utf-8")
    store = IndexStore(tmp_path / "index.json")
    indexer = FileIndexer(store)
    barrier = threading.Barrier(2)
    original_record_for = FileIndexer._record_for

    def wait_for_both_scans(path, record_type):
        barrier.wait(timeout=15)
        return original_record_for(path, record_type)

    monkeypatch.setattr(FileIndexer, "_record_for", staticmethod(wait_for_both_scans))
    results = []
    errors = []

    def run(root):
        try:
            results.append(indexer.scan([root], ignored_path_parts=frozenset()))
        except BaseException as error:
            errors.append(error)

    threads = [threading.Thread(target=run, args=(root,)) for root in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert not errors
    assert all(not thread.is_alive() for thread in threads)
    names = {item["name"] for item in store.load()["files"]}
    assert {"one.txt", "two.txt"} <= names


def test_successful_root_can_confirm_deletions_when_another_root_fails(tmp_path):
    successful = tmp_path / "successful"
    successful.mkdir()
    stale_path = successful / "removed.txt"
    stale_path.write_text("old", encoding="utf-8")
    missing = tmp_path / "temporarily-missing"
    store = IndexStore(tmp_path / "index.json")
    indexer = FileIndexer(store)
    initial = indexer.scan([successful], ignored_path_parts=frozenset())
    stale_id = initial["files"][0]["record_id"]
    stale_path.unlink()

    result = indexer.scan([missing, successful], ignored_path_parts=frozenset())

    record = next(item for item in result["files"] if item["record_id"] == stale_id)
    assert result["errors"]
    assert record["exists"] is False


def test_ignored_subtree_is_never_used_as_deletion_evidence(tmp_path):
    root = tmp_path / "selected"
    ignored = root / "cache"
    ignored.mkdir(parents=True)
    target = ignored / "preserve.txt"
    target.write_text("fixture", encoding="utf-8")
    store = IndexStore(tmp_path / "index.json")
    indexer = FileIndexer(store)
    first = indexer.scan([root], ignored_names=frozenset(), ignored_path_parts=frozenset())
    target_id = next(item["record_id"] for item in first["files"] if item["name"] == target.name)

    result = indexer.scan(
        [root],
        ignored_names=frozenset({"cache"}),
        ignored_path_parts=frozenset(),
    )

    preserved = next(item for item in result["files"] if item["record_id"] == target_id)
    assert preserved["exists"] is True


def test_cancelled_partial_scan_commits_discoveries_without_stale_deletions(tmp_path):
    root = tmp_path / "selected"
    root.mkdir()
    for name in ("old.txt", "new-a.txt", "new-b.txt", "new-c.txt"):
        (root / name).write_text(name, encoding="utf-8")
    store = IndexStore(tmp_path / "index.json")
    indexer = FileIndexer(store)
    initial = indexer.scan([root], ignored_path_parts=frozenset())
    old = next(item for item in initial["files"] if item["name"] == "old.txt")
    (root / "old.txt").unlink()
    cancel = threading.Event()

    def cancel_during_walk(progress):
        if progress.processed >= 1:
            cancel.set()

    result = indexer.scan(
        [root],
        cancel_event=cancel,
        progress_callback=cancel_during_walk,
        ignored_path_parts=frozenset(),
    )

    old_after = next(item for item in result["files"] if item["record_id"] == old["record_id"])
    assert old_after["exists"] is True
    assert store.load() == result


def test_progress_callback_exception_does_not_abort_or_hide_committed_scan(tmp_path):
    root = tmp_path / "selected"
    root.mkdir()
    (root / "file.txt").write_text("fixture", encoding="utf-8")
    store = IndexStore(tmp_path / "index.json")
    indexer = FileIndexer(store)

    def broken_callback(_progress):
        raise RuntimeError("UI callback failed")

    result = indexer.scan([root], progress_callback=broken_callback, ignored_path_parts=frozenset())

    assert any(item["name"] == "file.txt" for item in result["files"])
    assert store.load() == result


def test_selected_roots_inside_windows_protected_paths_require_explicit_flag(tmp_path, monkeypatch):
    protected = tmp_path / "Windows"
    selected = protected / "System32"
    selected.mkdir(parents=True)
    monkeypatch.setenv("WINDIR", str(protected))
    indexer = FileIndexer(IndexStore(tmp_path / "index.json"))

    with pytest.raises(ValueError, match="autorizacao explicita"):
        indexer.scan([selected], ignored_path_parts=frozenset())

    data = indexer.scan(
        [selected],
        ignored_path_parts=frozenset(),
        include_protected_roots=True,
    )
    assert data["roots"] == [str(selected.resolve())]


def test_interface_starts_only_selected_roots_in_background_and_polls_without_tk_from_worker(tmp_path, monkeypatch):
    monkeypatch.setattr("automacoes.indexador.DEFAULT_IGNORED_PATH_PARTS", frozenset())
    root = tmp_path / "only-this-folder"
    (root / "docs").mkdir(parents=True)
    target = root / "docs" / "report.final.docx"
    target.write_text("fixture", encoding="utf-8")
    store = IndexStore(tmp_path / "index.json")
    ui = _interface(FileIndexer(store))

    job = ui.iniciar_indexacao([str(root), str(root)])
    assert job is not None
    job.join(timeout=5)
    assert job.done and job.error is None

    indexed = store.load()
    assert indexed["roots"] == [str(root.resolve())]
    assert any(item["path"] == str(target.resolve()) for item in indexed["files"])
    assert any(item["path"] == str((root / "docs").resolve()) for item in indexed["folders"])

    engine = FileSearchEngine(store)
    assert engine.search("report.final", extension="docx", record_type="file")[0].path == target.resolve()
    assert engine.search("docs", record_type="folder")[0].path == (root / "docs").resolve()

    ui._poll_indexacao()
    ui.botao_cancelar_indexacao.configure.assert_called_with(state="disabled")
    assert "concluida" in ui.indexacao_status.configure.call_args.kwargs["text"].casefold()


def test_indexed_file_opens_only_after_explicit_result_selection(tmp_path, monkeypatch):
    root = tmp_path / "selected"
    root.mkdir()
    target = root / "report.docx"
    target.write_text("fixture", encoding="utf-8")
    store = IndexStore(tmp_path / "index.json")
    FileIndexer(store).scan([root], ignored_path_parts=frozenset())
    context = FileSearchContext()
    monkeypatch.setattr(local_executor, "FILE_CONTEXT", context)
    monkeypatch.setattr(local_executor, "FileSearchEngine", lambda: FileSearchEngine(store))
    opener = Mock()
    monkeypatch.setattr(local_executor.os, "startfile", opener, raising=False)

    search_response = local_executor.executar_intencao_local(
        interpret("Procure o arquivo report.docx no meu computador")
    )
    opener.assert_not_called()
    assert "report.docx" in search_response

    open_response = local_executor.executar_intencao_local(interpret("Abra o primeiro resultado"))
    opener.assert_called_once_with(str(target.resolve()))
    assert "Abertura solicitada" in open_response


def test_progress_callback_only_stores_progress_and_cancel_requests_job_stop():
    ui = _interface(Mock())
    job = SimpleNamespace(done=False, cancel=Mock())
    ui._index_job = job
    progress = ScanProgress(("selected",), current_path="selected/file.txt", processed=4, discovered=3)

    ui._receber_progresso_indexacao(progress)
    assert ui._index_progress_latest is progress
    ui.root.after.assert_not_called()
    assert ui.cancelar_indexacao() is True
    job.cancel.assert_called_once_with()


def test_ui_collects_multiple_roots_before_starting_indexation(monkeypatch):
    import interface

    ui = _interface(Mock())
    ui.iniciar_indexacao = Mock(return_value="job")
    monkeypatch.setattr(interface.filedialog, "askdirectory", Mock(side_effect=["C:/Docs", "D:/Projects"]))
    monkeypatch.setattr(interface.messagebox, "askyesno", Mock(side_effect=[True, False]))

    assert ui.selecionar_raizes_indexacao() == "job"
    ui.iniciar_indexacao.assert_called_once_with(["C:/Docs", "D:/Projects"])


def test_profile_switch_to_public_requests_index_cancellation(monkeypatch):
    import interface

    ui = _interface(Mock())
    ui.perfil_atual = "Privado"
    job = SimpleNamespace(done=False, cancel=Mock())
    ui._index_job = job
    ui._index_jobs = {"task": job}
    ui.botao_aula = Mock()
    ui.botao_print = Mock()
    ui.botao_perfil = Mock()
    ui.texto_perfil_id = "profile"
    ui._texto_perfil = Mock(return_value="Público")
    ui.atualizar_status = Mock()
    monkeypatch.setattr(interface.simpledialog, "askstring", Mock(return_value="mateus128"))

    ui.alterar_perfil()

    assert ui.perfil_atual == "Público"
    job.cancel.assert_called_once_with()
    ui.botao_indexar.configure.assert_called_with(state="disabled")


def test_close_cancels_index_jobs_and_ignores_late_callbacks():
    ui = _interface(Mock())
    job = SimpleNamespace(done=False, cancel=Mock(), state="cancelada", error=None)
    ui._index_job = job
    ui._index_jobs = {"task": job}
    progress = ScanProgress(("selected",), current_path="selected/file.txt", processed=1)

    assert ui.fechar() is True
    assert ui._closing is True
    job.cancel.assert_called_once_with()
    ui.root.destroy.assert_not_called()

    ui._receber_progresso_indexacao(progress, "task")
    ui._receber_conclusao_indexacao("task", job)
    assert ui._index_progress_by_job == {}
    assert ui._index_completion_by_job == {}
    ui.indexacao_status.configure.assert_not_called()

    job.done = True
    ui._aguardar_indexacoes_ao_fechar()
    ui.root.destroy.assert_called_once_with()


def test_interface_can_start_independent_jobs_while_another_is_active(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    store = IndexStore(tmp_path / "index.json")
    ui = _interface(FileIndexer(store))
    ui.perfil_atual = "Privado"

    first_job = ui.iniciar_indexacao([first])
    second_job = ui.iniciar_indexacao([second])
    first_job.join(timeout=5)
    second_job.join(timeout=5)

    assert first_job is not None and second_job is not None
    assert first_job.task_id != second_job.task_id
    assert len(ui._index_jobs) == 2

