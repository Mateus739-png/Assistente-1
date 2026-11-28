import os
import ctypes
import time
import logging

from .app_manager import APP_ALIASES, APP_REGISTRY, abrir_aplicativo, abrir_url_no_navegador

VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3


def abrir_programa(nome, mensagem, argumentos=()):
    aliases_executaveis = {
        "explorer.exe": "explorer",
        "calc.exe": "calculadora",
        "code": "vscode",
        "code.exe": "vscode",
        "msedge": "edge",
        "chrome.exe": "chrome",
    }
    chave = aliases_executaveis.get(nome.casefold()) or APP_ALIASES.get(nome.casefold())
    if not chave:
        logging.getLogger(__name__).error("Executavel sem cadastro seguro: %s", nome)
        return f"Nao encontrei um lancador cadastrado para {nome}."
    return abrir_aplicativo(chave, argumentos)

def abrir_link(link, mensagem):
    for spec in APP_REGISTRY.values():
        if spec.uri and spec.uri.casefold() == link.casefold():
            return abrir_aplicativo(spec.key)
    descricao = mensagem.removeprefix("Abrindo ").removesuffix(".")
    return abrir_url_no_navegador(link, descricao)

def abrir_edge():
    return abrir_programa(
        "edge",
        "Abrindo o Edge."
    )


def abrir_chrome():
    return abrir_programa(
        "chrome",
        "Abrindo o Google Chrome."
    )


def abrir_calculadora():
    return abrir_aplicativo("calculadora")


def abrir_explorador():
    return abrir_aplicativo("explorer")


def abrir_steam():
    return abrir_programa("steam", "Abrindo a Steam.")

def abrir_vscode():
    return abrir_programa("code", "Abrindo o VS Code.")

def abrir_whatsapp():
    return abrir_link(
        "https://web.whatsapp.com",
        "Abrindo o WhatsApp."
    )

def abrir_spotify():
    return abrir_aplicativo("spotify")

def abrir_discord():
    return abrir_aplicativo("discord")


# ==========================================================
# JOGOS STEAM
# ==========================================================

def abrir_rocket_league():
    return abrir_link(
        "steam://rungameid/252950",
        "Abrindo o Rocket League."
    )


def abrir_breakpoint():
    return abrir_link(
        "steam://rungameid/2231380",
        "Abrindo o Ghost Recon Breakpoint."
    )


def abrir_stormworks():
    return abrir_link(
        "steam://rungameid/573090",
        "Abrindo o Stormworks."
    )


def abrir_motorfest():
    return abrir_link(
        "steam://rungameid/2698940",
        "Abrindo o The Crew Motorfest."
    )


def abrir_carx_street():
    return abrir_link(
        "steam://rungameid/1119730",
        "Abrindo o CarX Street."
    )


def abrir_pubg():
    return abrir_link(
        "steam://rungameid/578080",
        "Abrindo o PUBG."
    )


def abrir_watch_dogs_2():
    return abrir_link(
        "steam://rungameid/447040",
        "Abrindo o Watch Dogs 2."
    )


# ==========================================================
# TLAUNCHER
# ==========================================================

def abrir_tlauncher():
    return abrir_aplicativo("tlauncher")


# ==========================================================
# PROJETO SEXTA-FEIRA
# ==========================================================

def abrir_projeto_sexta_feira():
    pasta = r"C:\SextaFeira"
    arquivos = [
        os.path.join(pasta, "main.py"),
        os.path.join(pasta, "teste_wake.py"),
        os.path.join(pasta, "vts.py"),
        os.path.join(pasta, "ia", "tts.py"),
    ]
    if not os.path.isdir(pasta):
        return f"N\u00e3o encontrei a pasta do projeto: {pasta}."

    arquivos_existentes = [arquivo for arquivo in arquivos if os.path.isfile(arquivo)]
    resultado = abrir_programa(
        "code",
        "Projeto Sexta-feira iniciado. VS Code est\u00e1 abrindo.",
        [pasta, *arquivos_existentes],
    )
    if resultado.startswith("N\u00e3o consegui"):
        return resultado

    resultado_link = abrir_link("https://chatgpt.com", "ChatGPT est\u00e1 abrindo.")
    if resultado_link.startswith("N\u00e3o consegui"):
        return resultado_link
    return "Projeto Sexta-feira iniciado. VS Code e ChatGPT est\u00e3o abrindo."

def _pressionar_tecla_midia(tecla):
    ctypes.windll.user32.keybd_event(
        tecla,
        0,
        0,
        0
    )

    ctypes.windll.user32.keybd_event(
        tecla,
        0,
        2,
        0
    )


def pausar_musica():
    _pressionar_tecla_midia(
        VK_MEDIA_PLAY_PAUSE
    )

    return "Música pausada."


def continuar_musica():
    _pressionar_tecla_midia(
        VK_MEDIA_PLAY_PAUSE
    )

    return "Música continuada."


def proxima_musica():
    _pressionar_tecla_midia(
        VK_MEDIA_NEXT_TRACK
    )

    return "Pulando para a próxima música."


def musica_anterior():
    _pressionar_tecla_midia(
        VK_MEDIA_PREV_TRACK
    )

    time.sleep(0.3)

    _pressionar_tecla_midia(
        VK_MEDIA_PREV_TRACK
    )

    return "Voltando para a música anterior."

# ==========================================================
# ABRIR ARQUIVO / PASTA GENERICAMENTE
# ==========================================================

from .caminhos import (
    PASTA_ASSISTENTE,
    PASTA_DOWNLOADS,
    encontrar_caminho,
    abrir_caminho_generico,
)


def _abrir_local(caminho, descricao):
    try:
        os.startfile(str(caminho))
        return f"Abrindo {descricao}."
    except (OSError, AttributeError):
        logging.getLogger(__name__).exception("Falha ao abrir caminho local %s", caminho)
        return f"Nao consegui abrir {descricao}."

def abrir_downloads():
    return _abrir_local(PASTA_DOWNLOADS, "a pasta Downloads")


def abrir_assistente():
    return _abrir_local(PASTA_ASSISTENTE, "a pasta do Assistente")


def abrir_main():
    return _abrir_local(PASTA_ASSISTENTE / "main.py", "o main.py")


def abrir_interface():
    return _abrir_local(PASTA_ASSISTENTE / "interface.py", "a interface")
