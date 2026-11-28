from pathlib import Path
from unittest.mock import Mock

from automacoes.app_lookup import ApplicationCandidate
from automacoes import app_manager


def test_open_uses_indexed_portable_application_without_real_execution(monkeypatch, tmp_path):
    executable = tmp_path / "Portable Tools" / "Demo.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"MZ")
    candidate = ApplicationCandidate("Demo", executable, score=1.0)

    monkeypatch.setattr(app_manager, "search_indexed_applications", lambda query, **kwargs: [candidate])
    spec, candidates = app_manager._resolve_for_open("demo")

    assert spec is not None
    assert spec.launchers == ((str(executable),),)
    assert candidates == [candidate]


def test_open_reports_ambiguous_index_results_without_starting_process(monkeypatch, tmp_path):
    first = ApplicationCandidate("Editor", tmp_path / "C" / "Editor.exe", score=.86)
    second = ApplicationCandidate("Editor", tmp_path / "D" / "Editor.exe", score=.86)
    monkeypatch.setattr(app_manager, "search_indexed_applications", lambda query, **kwargs: [first, second])
    popen = Mock()
    monkeypatch.setattr(app_manager.subprocess, "Popen", popen)

    result = app_manager.abrir_aplicativo("editor")

    assert "mais de um" in result
    popen.assert_not_called()
