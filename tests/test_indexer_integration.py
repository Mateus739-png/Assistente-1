import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from automacoes.file_context import FileSearchContext
from automacoes.file_search import FileSearchEngine
from automacoes.indexador import FileIndexer, ScanProgress
from automacoes.indice_store import IndexStore
from automacoes.intents import interpret
from automacoes import local_executor


def _interface(indexer):
    from interface import JarvisInterface

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.perfil_atual = "Privado"
    ui.file_indexer = indexer
    ui._index_job = None
    ui._index_progress_lock = threading.Lock()
    ui._index_progress_latest = None
    ui.root = SimpleNamespace(after=Mock())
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

