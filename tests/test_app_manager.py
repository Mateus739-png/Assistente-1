from types import SimpleNamespace
from unittest.mock import Mock

from automacoes import app_manager


def _window(hwnd=10):
    return {"hwnd": hwnd, "pid": 99, "process": "chrome.exe", "title": "Chrome"}


def test_open_existing_app_activates_window_without_launching_second_process(monkeypatch):
    monkeypatch.setattr(app_manager, "_window_records", lambda _spec: [_window()])
    activate = Mock(return_value=True)
    monkeypatch.setattr(app_manager, "_ativar_janela", activate)
    launch = Mock()
    monkeypatch.setattr(app_manager.subprocess, "Popen", launch)

    result = app_manager.abrir_aplicativo("chrome")

    assert "já estava aberto" in result
    activate.assert_called_once_with(10)
    launch.assert_not_called()


def test_youtube_opens_url_through_browser_and_checks_process(monkeypatch):
    monkeypatch.setattr(app_manager.webbrowser, "open", Mock(return_value=True))
    monkeypatch.setattr(app_manager, "_processes", lambda _spec: [object()])

    result = app_manager.abrir_aplicativo("youtube")

    assert "YouTube aberto" in result
    app_manager.webbrowser.open.assert_called_once_with("https://www.youtube.com", new=2)


def test_running_app_without_locatable_window_is_not_duplicated(monkeypatch):
    monkeypatch.setattr(app_manager, "_window_records", lambda _spec: [])
    monkeypatch.setattr(app_manager, "_processes", lambda _spec: [object()])
    launch = Mock()
    monkeypatch.setattr(app_manager.subprocess, "Popen", launch)

    result = app_manager.abrir_aplicativo("spotify")

    assert "não encontrei uma janela" in result
    launch.assert_not_called()


def test_new_app_launch_requires_a_located_window_or_process(monkeypatch):
    monkeypatch.setattr(app_manager, "_window_records", lambda _spec: [])
    monkeypatch.setattr(app_manager, "_processes", lambda _spec: [])
    monkeypatch.setattr(app_manager, "_resolve_launcher", lambda _spec: ["fake-app.exe"])
    launch = Mock()
    monkeypatch.setattr(app_manager.subprocess, "Popen", launch)
    monkeypatch.setattr(app_manager, "_wait_for_window", lambda _spec: [])

    result = app_manager.abrir_aplicativo("firefox")

    launch.assert_called_once_with(["fake-app.exe"])
    assert "confirmar" in result


def test_close_window_sends_close_and_verifies_window_disappears(monkeypatch):
    win32gui = SimpleNamespace(PostMessage=Mock())
    monkeypatch.setattr(app_manager, "_windows_api", lambda: (win32gui, None))
    monkeypatch.setattr(app_manager, "_window_records", Mock(side_effect=[[_window()], []]))

    result = app_manager.fechar_janela("chrome")

    assert "fechada e verificada" in result
    win32gui.PostMessage.assert_called_once_with(10, 0x0010, 0, 0)


def test_all_browser_windows_are_checked_after_close_requests(monkeypatch):
    win32gui = SimpleNamespace(PostMessage=Mock())
    monkeypatch.setattr(app_manager, "_windows_api", lambda: (win32gui, None))
    chrome = _window()
    monkeypatch.setattr(app_manager, "_window_records", Mock(side_effect=[[chrome], [], [], [], [], []]))

    result = app_manager.fechar_todas_janelas_navegadores()

    assert "fechadas e verificadas" in result
    win32gui.PostMessage.assert_called_once_with(10, 0x0010, 0, 0)


def test_terminate_is_allowlisted_and_verified(monkeypatch):
    process = SimpleNamespace(info={"pid": 42, "name": "chrome.exe"}, terminate=Mock())
    monkeypatch.setattr(app_manager, "_processes", Mock(side_effect=[[process], []]))
    monkeypatch.setattr(app_manager.psutil, "wait_procs", Mock(return_value=([process], [])))

    result = app_manager.encerrar_aplicativo("chrome")

    assert "encerrado e verificado" in result
    process.terminate.assert_called_once_with()


def test_system_explorer_process_cannot_be_terminated(monkeypatch):
    processes = Mock()
    monkeypatch.setattr(app_manager, "_processes", processes)

    result = app_manager.encerrar_aplicativo("explorer")

    assert "processo protegido" in result
    processes.assert_not_called()


def test_unknown_app_process_name_is_never_terminated(monkeypatch):
    monkeypatch.setattr(app_manager, "_processes", Mock())
    result = app_manager.encerrar_aplicativo("important system process")
    assert "não reconheci" in result.casefold()
    app_manager._processes.assert_not_called()


def test_minimize_and_maximize_verify_window_state(monkeypatch):
    iconic = {10: False}
    zoomed = {10: False}

    def show_window(hwnd, command):
        if command == 6:
            iconic[hwnd] = True
        elif command == 3:
            zoomed[hwnd] = True

    win32gui = SimpleNamespace(
        ShowWindow=Mock(side_effect=show_window),
        IsIconic=lambda hwnd: iconic[hwnd],
        IsZoomed=lambda hwnd: zoomed[hwnd],
        SetForegroundWindow=Mock(),
        GetForegroundWindow=lambda: 10,
    )
    monkeypatch.setattr(app_manager, "_windows_api", lambda: (win32gui, None))
    monkeypatch.setattr(app_manager, "_window_records", lambda _spec: [_window()])

    assert "minimizada e verificada" in app_manager.minimizar_aplicativo("chrome")
    assert "maximizada e verificada" in app_manager.maximizar_aplicativo("chrome")

def test_window_records_ignore_minimized_windows(monkeypatch):
    spec = app_manager.APP_REGISTRY["spotify"]
    process = SimpleNamespace(info={"pid": 42, "name": "spotify.exe"})
    monkeypatch.setattr(app_manager.psutil, "process_iter", lambda _fields: [process])
    visible = {10: True, 11: True}
    iconic = {10: True, 11: False}
    titles = {10: "Spotify", 11: "Spotify"}
    win32gui = SimpleNamespace(
        IsWindow=lambda hwnd: True,
        IsWindowVisible=lambda hwnd: visible[hwnd],
        IsIconic=lambda hwnd: iconic[hwnd],
        GetWindowText=lambda hwnd: titles[hwnd],
        EnumWindows=lambda callback, data: (callback(10, data), callback(11, data)),
    )
    win32process = SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (0, 42))
    monkeypatch.setattr(app_manager, "_windows_api", lambda: (win32gui, win32process))

    records = app_manager._window_records(spec)
    assert [item["hwnd"] for item in records] == [11]

def test_inspect_state_distinguishes_process_without_window_and_minimized(monkeypatch):
    process = object()
    monkeypatch.setattr(app_manager, "_processes", lambda _spec: [process])
    monkeypatch.setattr(app_manager, "_window_records", lambda _spec, **kwargs: [])
    assert app_manager.inspecionar_estado("spotify") == app_manager.AppState.EXECUTANDO_SEM_JANELA
    monkeypatch.setattr(app_manager, "_window_records", lambda _spec, **kwargs: [{"hwnd": 10, "minimized": True}])
    assert app_manager.inspecionar_estado("spotify") == app_manager.AppState.JANELA_MINIMIZADA
