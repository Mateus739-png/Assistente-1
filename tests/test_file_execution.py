from pathlib import Path
from unittest.mock import Mock

from automacoes import local_executor
from automacoes.file_context import FileSearchContext
from automacoes.file_search import FileSearchResult
from automacoes.intents import interpret


def test_open_second_result_validates_and_uses_selected_path(monkeypatch, tmp_path):
    first = tmp_path / "one.txt"
    second = tmp_path / "two.txt"
    first.write_text("1", encoding="utf-8")
    second.write_text("2", encoding="utf-8")
    context = FileSearchContext()
    context.remember("files", [
        FileSearchResult("one.txt", "one.txt", first, "file", "other", ".txt", .9, "exact"),
        FileSearchResult("two.txt", "two.txt", second, "file", "other", ".txt", .9, "exact"),
    ])
    monkeypatch.setattr(local_executor, "FILE_CONTEXT", context)
    starter = Mock()
    monkeypatch.setattr(local_executor.os, "startfile", starter, raising=False)

    result = local_executor.executar_intencao_local(interpret("Abra o segundo resultado"))

    starter.assert_called_once_with(str(second))
    assert "Abertura solicitada" in result


def test_search_does_not_open_and_cancel_clears_context(monkeypatch):
    context = FileSearchContext()
    monkeypatch.setattr(local_executor, "FILE_CONTEXT", context)
    engine = Mock()
    engine.search.return_value = []
    monkeypatch.setattr(local_executor, "FileSearchEngine", lambda: engine)
    starter = Mock()
    monkeypatch.setattr(local_executor.os, "startfile", starter, raising=False)

    result = local_executor.executar_intencao_local(interpret("Procure config.json"))
    cancel = local_executor.executar_intencao_local(interpret("cancela"))

    starter.assert_not_called()
    assert "encontrei resultados" in result
    assert "cancelada" in cancel
    assert context.session is None


def test_empty_search_is_a_completed_local_execution(monkeypatch):
    context = FileSearchContext()
    monkeypatch.setattr(local_executor, "FILE_CONTEXT", context)
    engine = Mock()
    engine.search.return_value = []
    monkeypatch.setattr(local_executor, "FileSearchEngine", lambda: engine)

    result = local_executor.executar_intencao_local(interpret("Procure config.json no pendrive"))

    assert result.startswith("Pesquisa concluida:")
    assert context.session is not None
    assert context.session.results == ()


def test_open_after_empty_search_does_not_fallback_to_global_search(monkeypatch):
    context = FileSearchContext()
    context.remember("arquivo.txt", [])
    monkeypatch.setattr(local_executor, "FILE_CONTEXT", context)
    engine = Mock()
    engine.search.return_value = [Mock(path=Path("C:/wrong/arquivo.txt"))]
    monkeypatch.setattr(local_executor, "FileSearchEngine", lambda: engine)
    starter = Mock()
    monkeypatch.setattr(local_executor.os, "startfile", starter, raising=False)

    from automacoes.intents import Intent
    intent = Intent(
        "open_file", "file", entities={"query": "arquivo.txt", "use_previous_search": True},
        canonical_command="abrir arquivo.txt", is_action=True,
    )
    result = local_executor.executar_intencao_local(intent)

    assert "Abertura nao realizada" in result
    engine.search.assert_not_called()
    starter.assert_not_called()


def test_executables_require_specific_authorization(monkeypatch, tmp_path):
    executable = tmp_path / "setup.exe"
    executable.write_bytes(b"MZ")
    context = FileSearchContext()
    context.remember("setup.exe", [FileSearchResult("setup.exe", "setup.exe", executable, "file", "other", ".exe", .9, "exact")])
    monkeypatch.setattr(local_executor, "FILE_CONTEXT", context)
    starter = Mock()
    monkeypatch.setattr(local_executor.os, "startfile", starter, raising=False)

    result = local_executor.executar_intencao_local(interpret("Abra o primeiro resultado"))

    starter.assert_not_called()
    assert "autorização específica" in result

def test_removable_search_is_filtered_and_context_is_reused_for_explicit_open(monkeypatch, tmp_path):
    target = tmp_path / "Primary key.txt"
    target.write_text("key", encoding="utf-8")
    item = FileSearchResult("usb-key", target.name, target, "file", "other", ".txt", .95, "exact", drive="E:")
    context = FileSearchContext()
    engine = Mock()
    engine.search.return_value = [item]
    monkeypatch.setattr(local_executor, "FILE_CONTEXT", context)
    monkeypatch.setattr(local_executor, "FileSearchEngine", lambda: engine)
    starter = Mock()
    monkeypatch.setattr(local_executor.os, "startfile", starter, raising=False)

    search_intent = interpret("Pesquise Primary key.txt no pendrive")
    result = local_executor.executar_intencao_local(search_intent)
    assert "Primary key.txt" in result
    assert engine.search.call_args.kwargs["removable_only"] is True
    assert starter.call_count == 0

    opened = local_executor.executar_intencao_local(interpret("Abra Primary key.txt"))
    starter.assert_called_once_with(str(target))
    assert "Abertura solicitada" in opened


def test_multiple_removable_results_require_selection(monkeypatch, tmp_path):
    first = tmp_path / "one" / "Primary key.txt"
    second = tmp_path / "two" / "Primary key.txt"
    first.parent.mkdir()
    second.parent.mkdir()
    first.write_text("1", encoding="utf-8")
    second.write_text("2", encoding="utf-8")
    context = FileSearchContext()
    context.remember("primary key.txt", [
        FileSearchResult("one", first.name, first, "file", "other", ".txt", .9, "exact", drive="E:"),
        FileSearchResult("two", second.name, second, "file", "other", ".txt", .89, "exact", drive="F:"),
    ])
    monkeypatch.setattr(local_executor, "FILE_CONTEXT", context)
    starter = Mock()
    monkeypatch.setattr(local_executor.os, "startfile", starter, raising=False)

    response = local_executor.executar_intencao_local(interpret("Abra Primary key.txt"))
    starter.assert_not_called()
    assert "2 resultado(s)" in response


def test_selected_file_is_revalidated_after_disconnect(monkeypatch, tmp_path):
    target = tmp_path / "Primary key.txt"
    target.write_text("key", encoding="utf-8")
    context = FileSearchContext()
    context.remember("primary key.txt", [FileSearchResult("key", target.name, target, "file", "other", ".txt", .9, "exact", drive="E:")])
    monkeypatch.setattr(local_executor, "FILE_CONTEXT", context)
    target.unlink()
    starter = Mock()
    monkeypatch.setattr(local_executor.os, "startfile", starter, raising=False)

    response = local_executor.executar_intencao_local(interpret("Abra Primary key.txt"))
    starter.assert_not_called()
    assert "indisponível" in response or "indisponivel" in response

def test_selected_file_is_rejected_when_drive_becomes_unavailable(monkeypatch, tmp_path):
    target = tmp_path / "Primary key.txt"
    target.write_text("key", encoding="utf-8")
    context = FileSearchContext()
    context.remember("primary key.txt", [FileSearchResult("key", target.name, target, "file", "other", ".txt", .9, "exact", drive="E:")])
    monkeypatch.setattr(local_executor, "FILE_CONTEXT", context)
    monkeypatch.setattr(local_executor, "_drive_available", lambda path: False)
    starter = Mock()
    monkeypatch.setattr(local_executor.os, "startfile", starter, raising=False)

    response = local_executor.executar_intencao_local(interpret("Abra Primary key.txt"))
    starter.assert_not_called()
    assert "indisponível" in response or "indisponivel" in response

def test_open_removable_drive_requires_single_available_drive(monkeypatch):
    from automacoes.unidades import DriveInfo
    monkeypatch.setattr(local_executor, "detect_drives", lambda: (DriveInfo("E:", "USB", "removable", True),))
    monkeypatch.setattr(local_executor, "_drive_available", lambda path: True)
    starter = Mock()
    monkeypatch.setattr(local_executor.os, "startfile", starter, raising=False)

    result = local_executor.executar_intencao_local(interpret("Abra o meu pendrive"))
    starter.assert_called_once()
    assert "unidade E:" in result
