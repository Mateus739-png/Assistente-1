"""Controle local de janelas e processos para aplicativos cadastrados."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import logging
import os
import shutil
import subprocess
import time
import webbrowser

import psutil

from .app_lookup import ApplicationCandidate, search_indexed_applications


logger = logging.getLogger(__name__)
_BROWSER_PROCESSES = ("chrome.exe", "msedge.exe", "firefox.exe")


@dataclass(frozen=True)
class AppSpec:
    key: str
    label: str
    aliases: tuple[str, ...]
    processes: tuple[str, ...]
    launchers: tuple[tuple[str, ...], ...] = ()
    uri: str | None = None
    url: str | None = None
    can_terminate: bool = True


class AppState(str, Enum):
    NAO_INICIADO = "nao_iniciado"
    INICIANDO = "iniciando"
    EXECUTANDO_SEM_JANELA = "executando_sem_janela"
    JANELA_MINIMIZADA = "janela_minimizada"
    JANELA_VISIVEL = "janela_visivel"
    JANELA_ATIVA = "janela_ativa"
    PRONTO = "pronto"
    ERRO = "erro"


def _windows_path(*parts):
    return os.path.join(*parts)


_APP_DATA = os.environ.get("APPDATA", "")
_LOCAL_APP_DATA = os.environ.get("LOCALAPPDATA", "")
_PROGRAM_FILES = os.environ.get("ProgramFiles", r"C:\Program Files")
_PROGRAM_FILES_X86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")


APP_REGISTRY = {
    "spotify": AppSpec(
        "spotify", "Spotify", ("spotify", "spotify app"), ("spotify.exe",),
        launchers=((_windows_path(_APP_DATA, "Spotify", "Spotify.exe"),), ("Spotify.exe",)),
        uri="spotify:",
    ),
    "youtube": AppSpec(
        "youtube", "YouTube", ("youtube", "youtube app", "youtube no navegador"), _BROWSER_PROCESSES,
        url="https://www.youtube.com", can_terminate=False,
    ),
    "chrome": AppSpec(
        "chrome", "Chrome", ("chrome", "google chrome"), ("chrome.exe",),
        launchers=(("chrome",), (_windows_path(_PROGRAM_FILES, "Google", "Chrome", "Application", "chrome.exe"),), (_windows_path(_PROGRAM_FILES_X86, "Google", "Chrome", "Application", "chrome.exe"),)),
    ),
    "edge": AppSpec(
        "edge", "Edge", ("edge", "microsoft edge"), ("msedge.exe",),
        launchers=(("msedge",), (_windows_path(_PROGRAM_FILES_X86, "Microsoft", "Edge", "Application", "msedge.exe"),), (_windows_path(_PROGRAM_FILES, "Microsoft", "Edge", "Application", "msedge.exe"),)),
    ),
    "firefox": AppSpec(
        "firefox", "Firefox", ("firefox", "mozilla firefox"), ("firefox.exe",),
        launchers=(("firefox",), (_windows_path(_PROGRAM_FILES, "Mozilla Firefox", "firefox.exe"),), (_windows_path(_PROGRAM_FILES_X86, "Mozilla Firefox", "firefox.exe"),)),
    ),
    "discord": AppSpec("discord", "Discord", ("discord",), ("discord.exe",), uri="discord:"),
    "steam": AppSpec(
        "steam", "Steam", ("steam",), ("steam.exe",),
        launchers=(("steam",), (_windows_path(_PROGRAM_FILES_X86, "Steam", "steam.exe"),), (_windows_path(_PROGRAM_FILES, "Steam", "steam.exe"),)),
    ),
    "explorer": AppSpec("explorer", "Explorador de Arquivos", ("explorer", "explorer.exe", "file explorer", "windows explorer"), ("explorer.exe",), launchers=(("explorer.exe",),), can_terminate=False),
    "calculadora": AppSpec("calculadora", "Calculadora", ("calculadora", "calculator", "calc.exe"), ("calculatorapp.exe", "calculator.exe", "calc.exe"), launchers=(("calc.exe",),)),
    "vscode": AppSpec(
        "vscode", "VS Code", ("vscode", "vs code", "visual studio code", "code", "code.exe"), ("code.exe",),
        launchers=(("code",), (_windows_path(_LOCAL_APP_DATA, "Programs", "Microsoft VS Code", "Code.exe"),), (_windows_path(_PROGRAM_FILES, "Microsoft VS Code", "Code.exe"),)),
    ),
    "whatsapp": AppSpec("whatsapp", "WhatsApp Web", ("whatsapp",), _BROWSER_PROCESSES, url="https://web.whatsapp.com", can_terminate=False),
    "rocket league": AppSpec("rocket league", "Rocket League", ("rocket league",), ("rocketleague.exe",), uri="steam://rungameid/252950"),
    "breakpoint": AppSpec("breakpoint", "Ghost Recon Breakpoint", ("breakpoint", "ghost recon breakpoint"), ("grb.exe", "ghostreconbreakpoint.exe"), uri="steam://rungameid/2231380"),
    "stormworks": AppSpec("stormworks", "Stormworks", ("stormworks",), ("stormworks.exe",), uri="steam://rungameid/573090"),
    "motorfest": AppSpec("motorfest", "The Crew Motorfest", ("motorfest", "the crew motorfest"), ("thecrew-motorfest.exe", "motorfest.exe"), uri="steam://rungameid/2698940"),
    "carx street": AppSpec("carx street", "CarX Street", ("carx street", "car x street"), ("carxstreet.exe",), uri="steam://rungameid/1119730"),
    "pubg": AppSpec("pubg", "PUBG", ("pubg",), ("tslgame.exe",), uri="steam://rungameid/578080"),
    "watch dogs 2": AppSpec("watch dogs 2", "Watch Dogs 2", ("watch dogs 2", "watch dogs"), ("watchdogs2.exe",), uri="steam://rungameid/447040"),
    "tlauncher": AppSpec("tlauncher", "TLauncher", ("tlauncher",), ("tlauncher.exe",), launchers=(("TLauncher.exe",), ("TLauncher",))),
    "browser": AppSpec("browser", "Navegador", ("browser", "web browser", "navegador"), _BROWSER_PROCESSES, can_terminate=False),
}

APP_ALIASES = {
    alias: spec.key
    for spec in APP_REGISTRY.values()
    for alias in spec.aliases
}
_PROCESSES_TO_APP = {
    process: spec.key
    for spec in APP_REGISTRY.values()
    for process in spec.processes
}
_PROTECTED_PROCESSES = {"explorer.exe", "system", "system idle process", "winlogon.exe", "csrss.exe", "services.exe", "lsass.exe"}


def _spec_from_candidate(candidate: ApplicationCandidate) -> AppSpec:
    """Converte um registro validado do ?ndice em especifica??o tempor?ria."""
    executable = candidate.path.name.casefold()
    key = candidate.name.casefold().strip() or candidate.path.stem.casefold()
    return AppSpec(
        key=key,
        label=candidate.name or candidate.path.stem,
        aliases=(key, candidate.path.stem.casefold(), executable),
        processes=(executable,),
        launchers=((str(candidate.path),),),
    )


def _app(key: str) -> AppSpec | None:
    key = APP_ALIASES.get(key.casefold().strip(), key.casefold().strip())
    known = APP_REGISTRY.get(key)
    if known is not None:
        return known
    candidates = search_indexed_applications(key, limit=1)
    return _spec_from_candidate(candidates[0]) if candidates else None


def _resolve_for_open(key: str) -> tuple[AppSpec | None, list[ApplicationCandidate]]:
    """Resolve aliases conhecidos ou retorna candidatos indexados."""
    normalized = key.casefold().strip()
    known_key = APP_ALIASES.get(normalized, normalized)
    known = APP_REGISTRY.get(known_key)
    if known is not None:
        return known, []
    candidates = search_indexed_applications(key)
    if len(candidates) != 1:
        return None, candidates
    return _spec_from_candidate(candidates[0]), candidates


def _processes(spec: AppSpec):
    matches = []
    allowed = {name.casefold() for name in spec.processes}
    for process in psutil.process_iter(["pid", "name"]):
        try:
            name = (process.info.get("name") or "").casefold()
            if name in allowed:
                matches.append(process)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return matches


def _windows_api():
    import win32gui
    import win32process
    return win32gui, win32process


def inspecionar_estado(key: str) -> AppState:
    """Inspeciona processo, janela e foco sem afirmar que o app esta pronto."""
    spec = _app(key)
    if spec is None:
        return AppState.ERRO
    try:
        processes = _processes(spec)
        if not processes:
            return AppState.NAO_INICIADO
        records = _window_records(spec, include_minimized=True)
        if not records:
            return AppState.EXECUTANDO_SEM_JANELA
        visible = [item for item in records if not item.get("minimized")]
        if not visible:
            return AppState.JANELA_MINIMIZADA
        win32gui, _ = _windows_api()
        foreground = win32gui.GetForegroundWindow()
        if any(item["hwnd"] == foreground for item in visible):
            return AppState.JANELA_ATIVA
        return AppState.JANELA_VISIVEL
    except Exception:
        logger.exception("Falha ao inspecionar estado de %s", spec.label)
        return AppState.ERRO


def _window_records(spec: AppSpec, *, include_minimized=False):
    try:
        win32gui, win32process = _windows_api()
        process_names = {name.casefold() for name in spec.processes}
        processes = {}
        for process in psutil.process_iter(["pid", "name"]):
            try:
                processes[process.info["pid"]] = (process.info.get("name") or "").casefold()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        records = []

        def visit(hwnd, _):
            try:
                is_window = getattr(win32gui, "IsWindow", lambda _hwnd: True)
                is_iconic = getattr(win32gui, "IsIconic", lambda _hwnd: False)
                if not is_window(hwnd) or not win32gui.IsWindowVisible(hwnd):
                    return True
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                process_name = processes.get(pid, "")
                if process_name not in process_names:
                    return True
                title = win32gui.GetWindowText(hwnd)
                if spec.key == "youtube" and "youtube" not in title.casefold():
                    return True
                minimized = bool(is_iconic(hwnd))
                if minimized and not include_minimized:
                    return True
                records.append({"hwnd": hwnd, "pid": pid, "process": process_name, "title": title, "minimized": minimized})
            except Exception:
                logger.debug("Não foi possível inspecionar a janela %s", hwnd, exc_info=True)
            return True

        win32gui.EnumWindows(visit, None)
        return records
    except Exception as erro:
        logger.exception("Falha ao enumerar janelas de %s", spec.label)
        raise RuntimeError("O Windows não permitiu consultar as janelas.") from erro


def _ativar_janela(hwnd):
    win32gui, _ = _windows_api()
    if not getattr(win32gui, "IsWindow", lambda _hwnd: True)(hwnd):
        return False
    win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
    win32gui.SetForegroundWindow(hwnd)
    if not win32gui.IsWindowVisible(hwnd):
        return False
    if getattr(win32gui, "IsIconic", lambda _hwnd: False)(hwnd):
        return False
    return win32gui.GetForegroundWindow() == hwnd


def _resolve_launcher(spec: AppSpec):
    for launcher in spec.launchers:
        path = launcher[0]
        if os.path.isabs(path) or os.path.dirname(path):
            if os.path.isfile(path):
                return [path, *launcher[1:]]
        else:
            found = shutil.which(path)
            if found:
                return [found, *launcher[1:]]
    return None


def _wait_for_window(spec: AppSpec, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        records = _window_records(spec)
        if records:
            return records
        time.sleep(0.15)
    return _window_records(spec)


def abrir_url_no_navegador(url: str, descricao: str, timeout=4.0):
    try:
        if not webbrowser.open(url, new=2):
            return f"Não consegui confirmar a abertura de {descricao}."
        browser = APP_REGISTRY["browser"]
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if _processes(browser):
                return f"{descricao} aberto no navegador."
            time.sleep(0.1)
        return f"O pedido para abrir {descricao} foi enviado, mas não localizei um processo de navegador."
    except Exception:
        logger.exception("Falha ao abrir URL no navegador (%s)", descricao)
        return f"Não consegui confirmar a abertura de {descricao}."


def abrir_aplicativo(key: str, argumentos=()):
    spec, candidates = _resolve_for_open(key)
    if spec is None:
        if candidates:
            options = "; ".join(str(item.path) for item in candidates[:5])
            return f"Encontrei mais de um aplicativo para {key}: {options}. Informe o caminho ou o nome completo."
        return f"O aplicativo {key} n?o est? cadastrado para abertura segura."
    if spec.url:
        return abrir_url_no_navegador(spec.url, spec.label)

    try:
        windows = _window_records(spec)
        if windows:
            if _ativar_janela(windows[0]["hwnd"]):
                return f"{spec.label} já estava aberto; trouxe a janela existente para frente."
            return f"{spec.label} está aberto, mas não consegui confirmar o foco da janela."
        if _processes(spec) and spec.key != "explorer":
            return f"{spec.label} está executando, mas não encontrei uma janela visível; não iniciei outra instância."

        if spec.uri:
            os.startfile(spec.uri)
        else:
            command = _resolve_launcher(spec)
            if command is None:
                return f"Não encontrei o executável cadastrado de {spec.label}."
            subprocess.Popen([*command, *argumentos])

        windows = _wait_for_window(spec)
        if windows:
            if _ativar_janela(windows[0]["hwnd"]):
                return f"{spec.label} aberto e janela confirmada."
            return f"O processo de {spec.label} iniciou, mas não consegui ativar a janela."
        if _processes(spec):
            return f"O processo de {spec.label} iniciou, mas não consegui confirmar uma janela visível."
        return f"Não consegui confirmar a abertura de {spec.label}."
    except Exception as erro:
        logger.exception("Falha ao abrir aplicativo %s", spec.key)
        return f"Não consegui abrir {spec.label}; verifique se ele está instalado."


def fechar_janela(key: str, *, todas=False):
    spec = _app(key)
    if spec is None or spec.key == "browser":
        return "Não reconheci o aplicativo para fechar a janela."
    try:
        windows = _window_records(spec)
        if not windows:
            return f"Não encontrei uma janela aberta de {spec.label}."
        selected = windows if todas else windows[:1]
        win32gui, _ = _windows_api()
        for record in selected:
            win32gui.PostMessage(record["hwnd"], 0x0010, 0, 0)  # WM_CLOSE
        deadline = time.monotonic() + 3.0
        remaining = selected
        while remaining and time.monotonic() < deadline:
            remaining_ids = {record["hwnd"] for record in _window_records(spec)}
            remaining = [record for record in selected if record["hwnd"] in remaining_ids]
            if remaining:
                time.sleep(0.1)
        if remaining:
            return f"Enviei o fechamento, mas ainda há janela(s) de {spec.label} abertas."
        return f"Janela de {spec.label} fechada e verificada."
    except Exception:
        logger.exception("Falha ao fechar janela de %s", spec.key)
        return f"Não consegui confirmar o fechamento da janela de {spec.label}."


def fechar_todas_janelas_navegadores():
    targets = []
    for key in ("chrome", "edge", "firefox"):
        spec = APP_REGISTRY[key]
        try:
            windows = _window_records(spec)
            if not windows:
                continue
            targets.append((spec, windows))
        except Exception:
            logger.exception("Falha ao fechar janelas do navegador %s", key)
            return f"Não consegui verificar as janelas de {spec.label}."
    if not targets:
        return "Não encontrei janelas abertas de Chrome, Edge ou Firefox."
    try:
        win32gui, _ = _windows_api()
        for spec, windows in targets:
            for record in windows:
                win32gui.PostMessage(record["hwnd"], 0x0010, 0, 0)
        deadline = time.monotonic() + 3.0
        remaining = targets
        while remaining and time.monotonic() < deadline:
            remaining = [(spec, _window_records(spec)) for spec, _ in targets]
            remaining = [(spec, windows) for spec, windows in remaining if windows]
            if remaining:
                time.sleep(0.1)
        if remaining:
            labels = ", ".join(spec.label for spec, _ in remaining)
            return f"Enviei o fechamento, mas ainda há janelas abertas: {labels}."
        return "Todas as janelas abertas de navegador foram fechadas e verificadas."
    except Exception:
        logger.exception("Falha ao fechar todas as janelas de navegador")
        return "Não consegui confirmar o fechamento das janelas de navegador."


def fechar_janela_atual():
    try:
        win32gui, win32process = _windows_api()
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return "Não encontrei uma janela ativa para fechar."
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        process = psutil.Process(pid)
        process_name = process.name().casefold()
        key = _PROCESSES_TO_APP.get(process_name)
        if key is None or key == "explorer":
            return "A janela ativa não pertence a um aplicativo cadastrado para fechamento seguro."
        win32gui.PostMessage(hwnd, 0x0010, 0, 0)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and win32gui.IsWindow(hwnd):
            time.sleep(0.1)
        if win32gui.IsWindow(hwnd):
            return "Enviei o fechamento, mas a janela ativa continua aberta."
        return "Janela ativa fechada e verificada."
    except Exception:
        logger.exception("Falha ao fechar a janela ativa")
        return "Não consegui confirmar o fechamento da janela ativa."


def encerrar_aplicativo(key: str):
    spec = _app(key)
    if spec is None:
        return "Não reconheci esse aplicativo para encerramento seguro."
    if not spec.can_terminate or any(name.casefold() in _PROTECTED_PROCESSES for name in spec.processes):
        return f"Não vou encerrar o processo protegido de {spec.label}; feche uma janela específica."
    try:
        processes = _processes(spec)
        if not processes:
            return f"{spec.label} não está em execução."
        for process in processes:
            process.terminate()
        _, alive = psutil.wait_procs(processes, timeout=3.0)
        if alive:
            return f"Enviei o encerramento, mas não consegui confirmar o término de {spec.label}."
        remaining = _processes(spec)
        if remaining:
            return f"Ainda há processos de {spec.label} em execução."
        return f"Processo de {spec.label} encerrado e verificado."
    except Exception:
        logger.exception("Falha ao encerrar processo de %s", spec.key)
        return f"Não consegui confirmar o encerramento de {spec.label}."


def _operar_janela(key: str, operacao: str):
    spec = _app(key)
    if spec is None:
        return "Não reconheci o aplicativo para essa operação de janela."
    try:
        windows = _window_records(spec)
        if not windows:
            return f"Não encontrei uma janela aberta de {spec.label}."
        win32gui, _ = _windows_api()
        success = True
        for record in windows:
            hwnd = record["hwnd"]
            if operacao == "minimize":
                win32gui.ShowWindow(hwnd, 6)  # SW_MINIMIZE
                success = success and bool(win32gui.IsIconic(hwnd))
            elif operacao == "maximize":
                win32gui.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
                success = success and bool(win32gui.IsZoomed(hwnd))
            elif operacao == "focus":
                success = success and _ativar_janela(hwnd)
        if not success:
            return f"Não consegui confirmar a operação de janela em {spec.label}."
        messages = {"minimize": "minimizada", "maximize": "maximizada", "focus": "trazida para frente"}
        return f"Janela de {spec.label} {messages[operacao]} e verificada."
    except Exception:
        logger.exception("Falha na operação %s para %s", operacao, key)
        return f"Não consegui confirmar essa operação em {spec.label}."


def minimizar_aplicativo(key: str):
    return _operar_janela(key, "minimize")


def maximizar_aplicativo(key: str):
    return _operar_janela(key, "maximize")


def trazer_para_frente(key: str):
    return _operar_janela(key, "focus")
