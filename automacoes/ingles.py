"""Normaliza comandos comuns em ingles para os intents existentes do Jarvis."""

import re


_APLICATIVOS = {
    "visual studio code": "vs code",
    "google chrome": "chrome",
    "microsoft edge": "edge",
    "calculator": "calculadora",
    "file explorer": "explorer",
    "windows explorer": "explorer",
    "explorer": "explorer",
    "web browser": "chrome",
    "youtube": "youtube",
    "spotify": "spotify",
    "whatsapp": "whatsapp",
    "discord": "discord",
    "steam": "steam",
    "chrome": "chrome",
    "edge": "edge",
    "google": "google",
    "vscode": "vs code",
    "rocket league": "rocket league",
    "ghost recon breakpoint": "breakpoint",
    "breakpoint": "breakpoint",
    "stormworks": "stormworks",
    "the crew motorfest": "motorfest",
    "motorfest": "motorfest",
    "carx street": "carx street",
    "watch dogs 2": "watch dogs 2",
    "pubg": "pubg",
    "tlauncher": "tlauncher",
    "downloads folder": "downloads",
    "downloads": "downloads",
    "assistant folder": "assistente",
    "assistant": "assistente",
}


def normalizar_comando_ingles(texto: str) -> str:
    """Converte intents ingleses conhecidos; mantem intacto o texto desconhecido."""
    if not isinstance(texto, str):
        return texto

    texto = texto.casefold().strip()
    texto = re.sub(r"[.!?,;:]+$", "", texto)
    texto = re.sub(r"^(?:(?:hey|hi)\s+)?jarvis[\s,:-]*", "", texto)
    texto = re.sub(
        r"^(?:please\s+|could you\s+|can you\s+|would you\s+|"
        r"will you\s+|i want you to\s+|i want to\s+|i would like you to\s+|"
        r"i would like to\s+)+",
        "",
        texto,
    )
    texto = re.sub(r"\s+(?:please|thanks|thank you)$", "", texto)
    if texto in {"yes", "yes please", "yeah", "yep", "sure", "confirm"}:
        return "sim"
    if texto in {"no", "no thanks", "no thank you", "cancel", "never mind", "nevermind"}:
        return "cancela"

    # Pedidos de reproducao no Spotify e no YouTube precisam preservar a consulta.
    padroes_midia = (
        (r"^(?:open|launch|start)\s+(?:the\s+)?youtube\s+(?:and\s+)?(?:play|watch)\s+(.+)$", "youtube"),
        (r"^(?:play|watch|stream)\s+(.+?)\s+(?:on|in)\s+youtube$", "youtube"),
        (r"^(?:play|watch|stream)\s+(.+?)\s+(?:on|in|using)\s+youtube$", "youtube"),
        (r"^(?:play|listen to|put on|start playing)\s+(.+?)\s+(?:on|in|using)\s+spotify$", "spotify"),
        (r"^(?:open|launch|start)\s+(?:the\s+)?spotify\s+(?:and\s+)?(?:play|listen to|put on|start playing)\s+(.+)$", "spotify"),
    )
    for padrao, destino in padroes_midia:
        correspondencia = re.match(padrao, texto)
        if correspondencia:
            acao = "toque" if destino == "spotify" else "assista"
            return f"{acao} {correspondencia.group(1).strip()} no {destino}"

    padroes_video = (
        r"^(?:open|show me)\s+(?:the\s+)?video\s+(?:of\s+)?(.+?)\s+(?:on|in)\s+youtube$",
        r"^(?:open|show me)\s+(?:the\s+)?clip\s+(?:of\s+)?(.+?)\s+(?:on|in)\s+youtube$",
    )
    for padrao in padroes_video:
        correspondencia = re.match(padrao, texto)
        if correspondencia:
            return f"abra o video de {correspondencia.group(1).strip()} no youtube"

    # Busca em plataformas e na web.
    buscas = (
        (r"^(?:search|find)\s+spotify\s+(?:for\s+)?(.+)$", "spotify"),
        (r"^(?:search|find)\s+(?:for\s+)?(.+?)\s+(?:on|in)\s+spotify$", "spotify"),
        (r"^(?:search|find)\s+youtube\s+(?:for\s+)?(.+)$", "youtube"),
        (r"^(?:search|find)\s+(?:for\s+)?(.+?)\s+(?:on|in)\s+youtube$", "youtube"),
    )
    for padrao, destino in buscas:
        correspondencia = re.match(padrao, texto)
        if correspondencia:
            return f"pesquise no {destino} {correspondencia.group(1).strip()}"

    busca_web = re.match(r"^(?:search|look up)\s+(?:the\s+)?(?:web|internet)\s+for\s+(.+)$", texto)
    if busca_web:
        return f"pesquise {busca_web.group(1).strip()} na internet"
    busca_simples = re.match(r"^(?:search|look up)\s+for\s+(.+)$", texto)
    if busca_simples:
        return f"pesquise {busca_simples.group(1).strip()} na internet"
    busca_google = re.match(r"^(?:search|look up|google)\s+(?:for\s+)?(.+?)\s+(?:on\s+google)?$", texto)
    if busca_google:
        return f"pesquise no google {busca_google.group(1).strip()}"

    traducao = re.match(r"^translate\s+(.+?)\s+(?:to|into)\s+(.+)$", texto)
    if traducao:
        return f"traduza {traducao.group(1).strip()} para {traducao.group(2).strip()}"

    # Agenda, arquivos, chamadas e comunicacao.
    timer = re.match(r"^(?:set|start)\s+(?:a\s+)?timer\s+(?:for\s+)?(.+)$", texto)
    if timer:
        duracao = timer.group(1).strip()
        for padrao, unidade in (
            (r"\b(?:seconds?|secs?)\b", "segundos"),
            (r"\b(?:minutes?|mins?)\b", "minutos"),
            (r"\b(?:hours?|hrs?)\b", "horas"),
        ):
            duracao = re.sub(padrao, unidade, duracao)
        return f"timer de {duracao}"

    email = re.match(
        r"^send\s+(?:an?\s+)?e-?mail\s+to\s+(.+?)\s+"
        r"(?:saying|with\s+(?:the\s+)?message)\s+(.+)$",
        texto,
    )
    if email:
        return f"enviar email para {email.group(1).strip()} dizendo {email.group(2).strip()}"

    mensagem_whatsapp = re.match(
        r"^send\s+(?:a\s+)?(?:whatsapp\s+)?message\s+to\s+(.+?)\s+"
        r"(?:saying|that\s+says)\s+(.+)$",
        texto,
    )
    if mensagem_whatsapp:
        return f"envia mensagem para {mensagem_whatsapp.group(1).strip()} dizendo {mensagem_whatsapp.group(2).strip()}"

    chamada = re.match(r"^(?:call|phone)\s+(.+?)(?:\s+on\s+whatsapp)?$", texto)
    if chamada:
        return f"ligar para {chamada.group(1).strip()}"

    abrir_arquivo = re.match(r"^open\s+(?:the\s+)?file\s+(.+)$", texto)
    if abrir_arquivo:
        return f"abrir arquivo {abrir_arquivo.group(1).strip()}"
    abrir_pasta = re.match(r"^open\s+(?:the\s+)?folder\s+(.+)$", texto)
    if abrir_pasta:
        return f"abrir a pasta {abrir_pasta.group(1).strip()}"

    # Captura, leitura da tela, modos e recursos do sistema.
    tela = (
        (r"^(?:analyze|analyse|describe)\s+(?:my\s+)?screen$", "analisa minha tela"),
        (r"^(?:what is|what's)\s+on\s+(?:my\s+)?screen$", "o que tem na minha tela"),
        (r"^(?:turn|switch)\s+(?:the\s+)?screen\s+off$", "desligar tela"),
        (r"^(?:turn|switch)\s+(?:the\s+)?screen\s+on$", "ligar tela"),
        (r"^(?:lock|lock down)\s+(?:my\s+)?(?:computer|screen|pc)$", "bloquear computador"),
        (r"^(?:extend|expand)\s+(?:my\s+)?(?:screens|displays|monitors)$", "estender telas"),
        (r"^(?:duplicate|mirror)\s+(?:my\s+)?(?:screens|displays|monitors)$", "duplicar telas"),
        (r"^(?:enable|activate|turn on)\s+(?:the\s+)?study mode$", "modo estudo"),
        (r"^(?:enable|activate|turn on)\s+(?:the\s+)?movie mode$", "modo filme"),
        (r"^(?:hang up|end)\s+(?:the\s+)?call$", "desliga a ligacao"),
        (r"^(?:take|capture)\s+(?:a\s+)?(?:screenshot|screen shot|print screen)$", "tirar print"),
    )
    for padrao, comando in tela:
        if re.match(padrao, texto):
            return comando

    # Controles simples de sistema e som.
    controles = (
        (r"^(?:shut down|turn off)\s+(?:my\s+)?(?:computer|pc)$", "desligar computador"),
        (r"^restart\s+(?:my\s+)?(?:computer|pc)$", "reiniciar computador"),
        (r"^(?:turn|switch)\s+bluetooth\s+on$|^enable\s+bluetooth$", "ligar bluetooth"),
        (r"^(?:turn|switch)\s+bluetooth\s+off$|^disable\s+bluetooth$", "desligar bluetooth"),
        (r"^(?:turn|switch)\s+on\s+bluetooth$", "ligar bluetooth"),
        (r"^(?:turn|switch)\s+off\s+bluetooth$", "desligar bluetooth"),
        (r"^(?:turn|set)\s+(?:the\s+)?volume\s+up$|^increase\s+(?:the\s+)?volume$", "aumentar volume"),
        (r"^(?:turn|set)\s+(?:the\s+)?volume\s+down$|^decrease\s+(?:the\s+)?volume$", "diminuir volume"),
        (r"^turn\s+up\s+(?:the\s+)?volume$|^raise\s+(?:the\s+)?volume$", "aumentar volume"),
        (r"^turn\s+down\s+(?:the\s+)?volume$|^lower\s+(?:the\s+)?volume$", "diminuir volume"),
        (r"^(?:what is|what's|check)\s+(?:the\s+)?volume$", "falar volume"),
        (r"^(?:pause|stop)\s+(?:the\s+)?music$", "pausar musica"),
        (r"^(?:pause|stop)\s+spotify$", "pausar musica"),
        (r"^(?:resume|continue)\s+(?:the\s+)?music$", "continuar musica"),
        (r"^(?:resume|continue)\s+spotify$", "continuar musica"),
        (r"^play\s+(?:the\s+)?music$", "continuar musica"),
        (r"^(?:play|skip to)\s+the\s+next\s+(?:song|track)$", "proxima musica"),
        (r"^(?:play|go to)\s+the\s+previous\s+(?:song|track)$", "musica anterior"),
        (r"^mute\s+(?:the\s+)?volume$", "mutar volume"),
        (r"^unmute\s+(?:the\s+)?volume$", "desmutar volume"),
        (r"^mute\s+spotify$", "mutar spotify"),
        (r"^unmute\s+spotify$", "desmutar spotify"),
        (r"^mute\s+discord$", "mutar discord"),
        (r"^unmute\s+discord$", "desmutar discord"),
        (r"^(?:start|begin)\s+(?:recording|record)\s+(?:the\s+)?(?:class|lecture)$", "iniciar gravacao da aula"),
        (r"^(?:stop|end|finish)\s+(?:recording|record)\s+(?:the\s+)?(?:class|lecture)$", "parar gravacao da aula"),
        (r"^(?:take|capture)\s+(?:a\s+)?(?:screenshot|screen shot|print screen)$", "tirar print"),
        (r"^(?:remember|save)\s+(?:that\s+)?(.+)$", None),
        (r"^(?:what do you remember|tell me what you remember)$", "o que voce lembra"),
        (r"^(?:what do you know about me)$", "o que voce sabe sobre mim"),
        (r"^forget\s+(.+)$", None),
    )
    for padrao, comando in controles:
        correspondencia = re.match(padrao, texto)
        if not correspondencia:
            continue
        if comando is not None:
            return comando
        if texto.startswith(("remember", "save")):
            return f"lembre que {correspondencia.group(1).strip()}"
        return f"esquece {correspondencia.group(1).strip()}"

    # Abrir aplicativos e jogos pelos nomes conhecidos no roteador atual.
    for alias in sorted(_APLICATIVOS, key=len, reverse=True):
        padrao = rf"^(?:open|launch|start)\s+(?:the\s+)?{re.escape(alias)}$"
        if re.match(padrao, texto):
            return f"abrir {_APLICATIVOS[alias]}"

    return texto
