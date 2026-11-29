"""Interpretação determinística de intenções Jarvis, separada da execução.

O módulo não chama automações: produz dados estruturados que podem ser
validados e encaminhados aos handlers legados.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import time
import unicodedata
from typing import Any

from .app_manager import APP_ALIASES
from .app_lookup import search_indexed_applications


@dataclass(frozen=True)
class Intent:
    intent: str
    category: str
    application: str | None = None
    entities: dict[str, Any] = field(default_factory=dict)
    language: str = "pt-BR"
    confidence: float = 0.0
    requires_clarification: bool = False
    is_action: bool = False
    canonical_command: str | None = None
    actions: tuple["Intent", ...] = ()
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "category": self.category,
            "application": self.application,
            "entities": dict(self.entities),
            "language": self.language,
            "confidence": self.confidence,
            "requires_clarification": self.requires_clarification,
            "is_action": self.is_action,
            "canonical_command": self.canonical_command,
            "actions": [action.to_dict() for action in self.actions],
            "reason": self.reason,
        }


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _language(text: str) -> str:
    words = set(_plain(text).split())
    pt = {"abre", "abro", "abrir", "quero", "tocar", "coloca", "musica", "por", "favor", "pesquisa", "pesquise", "e", "depois", "na", "no"}
    en = {"open", "launch", "play", "want", "put", "music", "please", "search", "on", "and", "then", "can", "you"}
    p, e = len(words & pt), len(words & en)
    if p and e:
        return "mixed"
    return "en" if e > p else "pt-BR"


def _result(name: str, category: str, command: str, text: str, *, app=None, entities=None, confidence=.9) -> Intent:
    return Intent(name, category, app, entities or {}, _language(text), confidence, False, True, command)


def _preserve_media_query(raw: str, fallback: str) -> str:
    pattern = re.compile(
        r"^(?:(?:can|could|would) you\s+|(?:please)\s+)?"
        r"(?:play|listen to|put on|toca|toque|coloca|coloque)\s+(.+?)"
        r"(?:\s+(?:on|in|no|na)\s+(?:spotify|youtube))?[.!?]*$",
        re.IGNORECASE,
    )
    match = pattern.match(raw.strip())
    return match.group(1).strip() if match else fallback


def _parse_music_control(command: str, raw: str) -> Intent | None:
    if re.search(r"\b(pause|stop|hold|suspend|pausa|pausar|pare|parar|interrompe|interromper|segura)\b.*\b(music|playback|spotify|musica|reproducao|faixa|song|track)\b|\b(put|place|coloca|coloque)\b.*\b(music|musica|spotify|playback)\b.*\b(on pause|on hold|em pausa|em espera)\b", command):
        return _result("pause_music", "music", "pausar musica", raw, app="spotify")
    if re.search(r"\b(go back|previous|prev|last|replay|rewind|volta para|volte para|voltar|musica anterior|faixa anterior|anterior)\b.*\b(song|track|music|musica|faixa|one)?\b|\b(back|volta|volte)\s+(?:to\s+)?(?:the\s+)?(?:previous|last|anterior)\b|\bplay\s+(?:the\s+)?(?:previous|last)\s+(?:song|track)\b", command):
        return _result("previous_track", "music", "musica anterior", raw, app="spotify")
    if re.search(r"\b(unpause|resume|continue|restart|keep playing|start playing|retoma|retomar|continua|continuar|despausa|despausar|volta|voltar)\b.*\b(music|playback|spotify|musica|reproducao|faixa)\b|\b(play|toca|toque)\b\s+(?:the\s+|a\s+)?music\b|\bpick up where (?:it|we) left off\b|\bcontinua(?:r)? de onde parou\b|\bkeep the music going\b", command):
        return _result("resume_music", "music", "continuar musica", raw, app="spotify")
    if re.search(r"\b(skip|next|advance|move on to|pula|pular|pule|passe para|passa para|proxima|prox|avanca|avance)\b.*\b(song|track|music|musica|faixa|essa|this|proxima|next)\b|\b(skip|pula|pule)\s+(?:this\s+|essa\s+)?(?:one|song|track|musica|faixa)?$|\bplay\s+(?:the\s+)?next\s+(?:song|track)\b", command):
        return _result("next_track", "music", "proxima musica", raw, app="spotify")
    if re.search(r"\b(mute|silence|mutar|muta|silencia|silenciar)\b.*\b(spotify|music|musica|playback)\b", command):
        return _result("mute_music", "music", "mutar spotify", raw, app="spotify")
    if re.search(r"\b(unmute|unsilence|desmutar|desmuta|tira do mudo)\b.*\b(spotify|music|musica|playback)\b", command):
        return _result("unmute_music", "music", "desmutar spotify", raw, app="spotify")
    return None


def _parse_preference(text: str, plain: str) -> Intent | None:
    domains = {"music": "music", "musica": "music", "language": "language", "idioma": "language"}
    language = _language(text)
    patterns = (
        (r"^(?:remember|save|store|guarde|guarda|lembre|lembra)(?: (?:that|que))? (?:i |eu )?(?:prefer|prefiro|prefere) (.+?) (?:for|on|in|para|de) (music|musica|language|idioma)$", "save"),
        (r"^(?:change|update|mude|altere|atualize) (?:my |minha )?(?:preference|preferencia) (?:for|of|de) (music|musica|language|idioma) (?:to|para|por) (.+)$", "save"),
        (r"^(?:forget|delete|remove|esquece|esqueca|apague|remova) (?:my |minha )?(?:preference|preferencia) (?:for|of|de) (music|musica|language|idioma)$", "forget"),
        (r"^(?:what is|what's|tell me) (?:my )?(?:preference for|preference about) (music|musica|language|idioma)$", "get"),
        (r"^(?:qual e|qual) (?:a )?(?:minha )?(?:preferencia de|preferencia para|preferencia sobre) (music|musica|language|idioma)$", "get"),
    )
    for pattern, operation in patterns:
        match = re.match(pattern, plain)
        if not match:
            continue
        if operation == "save":
            if pattern.startswith("^(?:remember"):
                value, domain = match.groups()
            else:
                domain, value = match.groups()
            return Intent("save_preference", "memory", entities={"operation": operation, "key": domains[domain], "value": value}, language=language, confidence=.9, is_action=True, reason="explicit_preference_request")
        if operation == "forget":
            return Intent("forget_preference", "memory", entities={"operation": operation, "key": domains[match.group(1)]}, language=language, confidence=.9, is_action=True, reason="explicit_preference_request")
        return Intent("get_preference", "memory", entities={"operation": operation, "key": domains[match.group(1)]}, language=language, confidence=.9, is_action=True, reason="preference_query")

    if re.match(r"^(?:list|show|tell me|quais|mostre|liste) (?:my |minhas |as )?(?:preferences|preferencias)$", plain):
        return Intent("list_preferences", "memory", entities={"operation": "list"}, language=language, confidence=.9, is_action=True, reason="preference_query")
    return None


def _parse_volume_request(text: str, plain: str | None = None) -> Intent | None:
    command = re.sub(r"\s+", " ", plain if plain is not None else _plain(text).strip())
    command = re.sub(r"[.!?,;:]+$", "", command).strip()
    command = re.sub(r"^(?:hey jarvis[, ]*|jarvis[, ]*)", "", command)
    command = re.sub(r"^(?:(?:por favor|please)\s+)+", "", command)
    command = re.sub(
        r"^(?:(?:could|can|would) you(?: please)?|voce pode|poderia|pode|"
        r"quero que voce|eu quero|gostaria de)\s+",
        "",
        command,
    )

    get_patterns = (
        r"^(?:what(?:'s| is)?|check|tell me)\s+(?:the\s+)?(?:current\s+)?volume$",
        r"^(?:qual|quanto)\s+(?:e\s+)?(?:o\s+)?volume(?:\s+atual)?$",
        r"^(?:consultar|verificar|falar)\s+(?:o\s+)?volume$",
    )
    if any(re.match(pattern, command) for pattern in get_patterns):
        return _result("get_volume", "volume", "falar volume", text, confidence=.96)

    mute_patterns = (
        r"^(?:mute|silence|mute the|silence the|mutar|muta|mutar o|silencia|silencie|silenciar|silenciar o)\s*(?:(?:the|o|a)\s+)?(?:computer|pc|sound|audio|volume|computador|som|audio|volume)?$",
        r"^(?:unmute|unsilence|unmute the|tira do mudo|tira o mudo|desmutar|desmuta|reativa|reativar|reativar som)\s*(?:(?:the|o|a)\s+)?(?:computer|pc|sound|audio|volume|computador|som|audio|volume)?$",
    )
    if re.match(mute_patterns[0], command):
        return _result("mute_volume", "volume", "silenciar computador", text, confidence=.96)
    if re.match(mute_patterns[1], command):
        return _result("unmute_volume", "volume", "reativar som", text, confidence=.96)

    if command in {
        "deixa no volume maximo", "deixe no volume maximo", "coloca no volume maximo",
        "coloque no volume maximo", "volume no maximo", "no volume maximo", "volume maximo",
        "deixa no maximo", "deixe no maximo", "coloca no maximo", "coloque no maximo",
        "maximum volume", "volume at maximum", "volume to maximum",
    }:
        return _result("set_volume", "volume", "definir volume 100", text, entities={"value": 100}, confidence=.95)
    if command in {
        "coloca no minimo", "coloque no minimo", "deixa no minimo", "deixe no minimo",
        "coloca no volume minimo", "coloque no volume minimo", "deixa no volume minimo",
        "deixe no volume minimo", "volume no minimo", "no volume minimo", "volume minimo",
        "minimum volume", "volume at minimum", "volume to minimum",
    }:
        return _result("set_volume", "volume", "definir volume 0", text, entities={"value": 0}, confidence=.95)

    max_match = re.match(r"^(?:deixa|deixe|coloca|coloque)\s+(?:o\s+)?(?:volume\s+)?(?:no\s+volume\s+)?(?:no\s+|em\s+)?(?:maximo|maximum|max)$", command)
    max_match = max_match or re.match(r"^(?:volume\s+)?(?:no\s+)?(?:maximo|maximum|max)$", command)
    if max_match:
        return _result("set_volume", "volume", "definir volume 100", text, entities={"value": 100}, confidence=.95)
    min_match = re.match(r"^(?:deixa|deixe|coloca|coloque)\s+(?:o\s+)?(?:volume\s+)?(?:no\s+volume\s+)?(?:no\s+|em\s+)?(?:minimo|minimum|min)$", command)
    min_match = min_match or re.match(r"^(?:volume\s+)?(?:no\s+)?(?:minimo|minimum|min)$", command)
    if min_match:
        return _result("set_volume", "volume", "definir volume 0", text, entities={"value": 0}, confidence=.95)

    absolute = re.match(
        r"^(?:(?:set|put|place|leave|coloca|coloque|deixa|deixe|define|defina|definir|ajusta|ajuste)\s+)?"
        r"(?:(?:the|o|a)\s+)?volume\s+(?:(?:to|at|em|para|no)\s+)?(\d{1,3})\s*%?$",
        command,
    )
    absolute = absolute or re.match(
        r"^(?:set|put|place|leave|coloca|coloque|deixa|deixe|define|defina|definir|ajusta|ajuste)\s+"
        r"(?:(?:the|o|a)\s+)?volume\s+(?:to|at|em|para|no)\s+(\d{1,3})\s*%?$",
        command,
    )
    absolute = absolute or re.match(
        r"^(?:increase|raise|turn up|aumenta|aumente|suba)\s+(?:(?:the|o|a)\s+)?volume\s+(?:to|para)\s+(\d{1,3})\s*%?$",
        command,
    )
    absolute = absolute or re.match(
        r"^(?:decrease|lower|turn down|diminui|diminua|baixa|baixe)\s+(?:(?:the|o|a)\s+)?volume\s+(?:to|para)\s+(\d{1,3})\s*%?$",
        command,
    )
    if absolute:
        value = int(absolute.group(1))
        if not 0 <= value <= 100:
            return Intent("set_volume", "volume", entities={"value": value}, language=_language(text), confidence=.95, requires_clarification=True, is_action=True, reason="volume_out_of_range")
        return _result("set_volume", "volume", f"definir volume {value}", text, entities={"value": value}, confidence=.96)

    increase = re.match(
        r"^(?:increase|raise|turn up|aumenta|aumente|suba|subir|aumentar)"
        r"(?:\s+(?:(?:the|o|a)\s+)?volume)?(?:\s+(?:by|em|por))?\s*"
        r"(\d+)?\s*(?:points?|pontos?|%)?$",
        command,
    )
    decrease = re.match(
        r"^(?:decrease|lower|turn down|diminui|diminua|baixa|baixe|diminuir|reduzir)"
        r"(?:\s+(?:(?:the|o|a)\s+)?volume)?(?:\s+(?:by|em|por))?\s*"
        r"(\d+)?\s*(?:points?|pontos?|%)?$",
        command,
    )
    if increase or decrease:
        match = increase or decrease
        has_volume = "volume" in command
        delta = int(match.group(1) or 10)
        if not has_volume and match.group(1) is None:
            return None
        sign = 1 if increase else -1
        operation = "aumentar" if increase else "diminuir"
        return _result("adjust_volume", "volume", f"{operation} volume {delta}", text, entities={"delta": sign * delta}, confidence=.94)
    return None


_FILE_EXTENSION_WORDS = frozenset({
    "7z", "avi", "bat", "bmp", "c", "cpp", "csv", "doc", "docx", "exe",
    "gif", "heic", "html", "ico", "jpeg", "jpg", "js", "json", "m4a",
    "mkv", "mov", "mp3", "mp4", "msi", "odt", "pdf", "png", "ppt",
    "pptx", "ps1", "py", "rar", "rtf", "sh", "svg", "txt", "wav",
    "webp", "wma", "wmv", "xls", "xlsx", "xml", "zip",
})


def _extract_file_scope(target: str) -> tuple[str, bool, str | None, str | None]:
    """Remove o escopo final sem confundir a unidade com parte do nome."""
    value = re.sub(r"\s+", " ", target.strip()).rstrip(" ,;.!?")
    removable_only = False
    drive = None
    scope = None

    unit = re.search(
        r"\s+(?:na|no|em|on|in)\s+(?:unidade|drive|disco)\s*([a-z])\s*:?\s*$",
        value,
        re.IGNORECASE,
    )
    if unit:
        value = value[:unit.start()].strip()
        drive = f"{unit.group(1).upper()}:"
        scope = "drive"

    all_removable = re.search(
        r"\s+(?:em|nas|nos|no|na|in|on)\s+(?:todas?\s+)?(?:as?\s+)?"
        r"(?:unidades|discos|drives)\s+removiveis?"
        r"(?:\s+e\s+(?:informe|mostre|show)\s+(?:o\s+)?(?:caminho|path).*)?$",
        value,
        re.IGNORECASE,
    )
    if all_removable:
        value = value[:all_removable.start()].strip()
        removable_only = True
        scope = scope or "removable"

    removable = re.search(
        r"\s+(?:no|na|em|on|in)\s+(?:(?:meu|minha|meus|minhas|my|the)\s+)?"
        r"(?:pen\s*drive|pendrive|usb(?:\s+drive)?|"
        r"unidade\s+removivel|disco\s+removivel|dispositivo\s+(?:movel|removivel)|"
        r"removable\s+(?:drive|device)|mobile\s+device)s?\s*$",
        value,
        re.IGNORECASE,
    )
    if removable:
        value = value[:removable.start()].strip()
        removable_only = True
        scope = scope or "removable"

    computer = re.search(
        r"\s+(?:no|na|em|on|in)\s+(?:(?:meu|minha|my|the)\s+)?"
        r"(?:computador|computer|pc)(?:\s+local)?\s*$",
        value,
        re.IGNORECASE,
    )
    if computer:
        value = value[:computer.start()].strip()
        scope = "computer"

    return value.strip(), removable_only, drive, scope


def _parse_file_target(target: str, *, forced_type: str | None = None) -> dict[str, Any]:
    """Separa nome, extensao e tipo de registro da consulta original."""
    value = re.sub(r"\s+", " ", target.strip()).rstrip(" ,;.!?")
    record_type = forced_type

    kind = re.match(
        r"^(?:(?:o|a|os|as|um|uma|the|my|meu|minha)\s+)*"
        r"(arquivos?|files?|pastas?|folders?|diretorios?|directories)(?:\s+|$)",
        value,
        re.IGNORECASE,
    )
    if kind:
        word = kind.group(1).casefold()
        record_type = "folder" if word.startswith(("pasta", "folder", "diretor", "director")) else "file"
        value = value[kind.end():].strip()
        value = re.sub(r"^(?:de|do|da|dos|das)\s+", "", value, flags=re.IGNORECASE)

    extension = None
    extension_marker = re.search(
        r"(?:^|\s+)(?:(?:com|with)\s+)?(?:extensao|extension)\s+\.?([a-z0-9][a-z0-9_-]{0,11})\s*$",
        value,
        re.IGNORECASE,
    )
    if extension_marker:
        extension = f".{extension_marker.group(1).casefold()}"
        value = value[:extension_marker.start()].strip()
        value = re.sub(r"\s+com$", "", value, flags=re.IGNORECASE).strip()

    if extension is None:
        dotted = re.match(r"^(.+)\.([a-z0-9][a-z0-9_-]{0,11})$", value, re.IGNORECASE)
        if dotted:
            value, suffix = dotted.groups()
            extension = f".{suffix.casefold()}"
            record_type = record_type or "file"
        elif record_type != "folder":
            bare = re.match(r"^(.+?)\s+([a-z0-9]{1,12})$", value, re.IGNORECASE)
            if bare and bare.group(2).casefold() in _FILE_EXTENSION_WORDS:
                value, suffix = bare.groups()
                extension = f".{suffix.casefold()}"
                record_type = record_type or "file"

    name = re.sub(r"\s+", " ", value).strip()
    filename = f"{name}{extension}" if extension and name else name
    return {
        # query conserva o nome completo aceito por chamadas antigas.
        "query": filename,
        "name": name,
        "filename": filename,
        "extension": extension,
        "record_type": record_type,
        "result_type": record_type,
    }


def _file_scope_entities(removable_only: bool, drive: str | None, scope: str | None) -> dict[str, Any]:
    return {"scope": scope, "drive": drive, "removable_only": removable_only}


def _scope_suffix(removable_only: bool, drive: str | None, scope: str | None) -> str:
    if drive:
        return f" na unidade {drive}"
    if removable_only or scope == "removable":
        return " no pendrive"
    if scope == "computer":
        return " no meu computador"
    return ""


def _parse_file_request(text: str, plain: str) -> Intent | None:
    """Reconhece operacoes locais de arquivo sem consultar a IA."""
    language = _language(text)
    no_open = re.match(
        r"^(?:pesquise|pesquisar|procura|procure|procurar|encontre|encontrar|find|search)\s+(.+?)(?:\s*,?\s+mas\s+nao\s+abra|\s*,?\s+sem\s+abrir)$",
        plain,
    )
    if no_open:
        target, removable_only, drive, scope = _extract_file_scope(no_open.group(1))
        entities = _parse_file_target(target)
        entities.update(_file_scope_entities(removable_only, drive, scope))
        entities["open_after_search"] = False
        record_type = entities["record_type"]
        label = "pasta " if record_type == "folder" else ("arquivo " if record_type == "file" else "")
        name = "search_folder" if record_type == "folder" else "search_file"
        command = f"pesquisar {label}{entities['query']}{_scope_suffix(removable_only, drive, scope)}"
        return _result(name, "file", command, text, entities=entities, confidence=.9)

    if plain in {"cancela", "cancelar", "nao abre", "nao abra", "deixa quieto", "interrompe", "cancel", "do not open"}:
        return Intent("cancel_file", "file", language=language, confidence=.96, is_action=True, reason="cancel_file_operation")
    if re.match(r"^(?:liste|listar|list|mostre|mostrar)\s+(?:as?\s+)?(?:unidades|drives|discos)(?:\s+conectadas?|available)?$", plain):
        return _result("list_drives", "file", "listar unidades", text, entities={}, confidence=.96)
    if re.match(r"^(?:identifique|identificar|detecte|detectar|quais|liste|listar|list|mostre|mostrar)\s+(?:as?\s+|minhas?\s+|meus?\s+)?(?:pendrives|discos removiveis|unidades removiveis|removable drives|usb drives)(?:\s+.*)?$", plain):
        return _result("list_removable_drives", "file", "listar unidades removiveis", text, confidence=.96)
    if re.match(r"^(?:liste|listar|list|mostre|mostrar)\s+(?:todos?\s+)?(?:os\s+)?arquivos(?:\s+.*)?$", plain):
        return _result("list_files", "file", "listar arquivos", text, confidence=.86)

    if re.match(
        r"^(?:abra|abrir|open)\s+(?:(?:o|a|the)\s+)?(?:(?:meu|minha|my)\s+)?(?:pen\s*drive|pendrive|usb|unidade removivel|disco removivel|dispositivo movel|dispositivo removivel)s?$",
        plain,
    ):
        return _result(
            "open_folder",
            "file",
            "abrir pendrive",
            text,
            entities={"query": "", "name": "", "filename": "", "record_type": "folder", "result_type": "folder", "scope": "removable", "drive": None, "removable_only": True, "open_drive": True},
            confidence=.94,
        )

    location_match = re.match(r"^(?:mostre onde|mostre o caminho(?: completo)?|show where|show the full path|onde esta|onde est|where is)\s*(.*)$", plain)
    if location_match:
        target = location_match.group(1).strip()
        if not target or re.search(r"\b(?:encontrado|encontrada|resultado atual|ultimo resultado)\b", target):
            return _result("locate_file", "file", "localizar resultado atual", text, entities={"reference": "ultimo"}, confidence=.92)
        if re.search(r"\b(?:esse|este|esta|isso|this|that)\s+(?:arquivo|file|resultado|result)\b", target):
            return _result("locate_file", "file", "localizar resultado atual", text, entities={"reference": "ultimo"}, confidence=.9)
        if re.search(r"\b(?:arquivo|file|pasta|folder|isso|esse|essa|resultado|result)\b", target):
            return _result("locate_file", "file", f"localizar {target}", text, entities={"reference": target}, confidence=.88)
    if re.match(r"^(?:nao abra)\s+(?:ainda,?\s+)?(?:so)\s+(?:mostre|mostrar)\s+(?:o\s+)?caminho", plain):
        return _result("locate_file", "file", "localizar resultado atual", text, entities={"reference": "ultimo"}, confidence=.9)

    open_match = re.match(r"^(?:abro|abra|abrir|abri|open|open up)\s+(.+)$", plain)
    if open_match:
        target = re.sub(r"^(?:o|a|the)\s+", "", open_match.group(1).strip()).strip()
        if target in {"file explorer", "the file explorer", "windows explorer", "the windows explorer", "explorador de arquivos", "o explorador de arquivos"}:
            return None
        file_like = bool(
            re.search(r"\.[a-z0-9]{1,8}$", target)
            or re.search(r"\b(?:arquivo|file|pasta|folder|diretorio|directory|resultado|result)\b", target)
            or target in {"primeiro", "primeira", "primeiro resultado", "first", "first result", "segundo", "segundo resultado", "second", "second result", "terceiro", "third", "ultimo", "last"}
            or re.search(r"\b(?:pendrive|pen\s*drive|usb|dispositivo movel|dispositivo removivel)\b", target)
            or re.search(r"\b[a-z]\s*:", target)
            or (target.split() and target.split()[-1] in _FILE_EXTENSION_WORDS and len(target.split()) > 1)
        )
        if not file_like:
            return None
        reference_targets = {"primeiro resultado", "primeira", "first result", "segundo", "segundo resultado", "second result", "terceiro", "third", "ultimo", "ultimo resultado", "last", "arquivo encontrado", "resultado encontrado", "found file", "found result"}
        if target in reference_targets or re.search(r"\b[a-z]\s*:", target):
            reference = "ultimo" if target in {"arquivo encontrado", "resultado encontrado", "found file", "found result", "ultimo resultado"} else target
            return _result("open_file", "file", f"abrir {target}", text, entities={"reference": reference}, confidence=.9)
        target, removable_only, drive_scope, scope = _extract_file_scope(target)
        entities = _parse_file_target(target)
        record_type = entities["record_type"] or "file"
        entities["record_type"] = entities["result_type"] = record_type
        entities.update(_file_scope_entities(removable_only, drive_scope, scope))
        label = "pasta " if record_type == "folder" else "arquivo "
        canonical = f"abrir {label}{entities['query']}{_scope_suffix(removable_only, drive_scope, scope)}"
        return _result("open_folder" if record_type == "folder" else "open_file", "file", canonical, text, entities=entities, confidence=.87)

    if re.match(r"^(?:pesquise|pesquisar|procure|procurar|encontre|encontrar|find|search)\s+(?:em|nas|nos)\s+(?:todas?\s+)?(?:as?\s+)?unidades removiveis$", plain):
        return _result("search_file", "file", "pesquisar arquivos no pendrive", text, entities={"query": "", "name": "", "filename": "", "extension": None, "record_type": "file", "result_type": "file", "scope": "removable", "drive": None, "removable_only": True}, confidence=.9)

    search_match = re.match(r"^(?:pesquise|pesquisar|procura|procure|procurar|encontre|encontrar|find|search|locate)\s+(.+)$", plain)
    if search_match:
        raw_target = search_match.group(1).strip()
        has_scope = bool(re.search(r"\b(?:computador|computer|pc|pendrive|pen\s*drive|usb|dispositivo movel|dispositivo removivel|unidades removiveis|drive|unidade)\b", raw_target))
        has_file_marker = bool(re.search(r"\.[a-z0-9]{1,8}\b|\b(?:arquivo|arquivos|file|files|pasta|folder|diretorio|directory|extensao|extension)\b", raw_target))
        bare_extension = bool(raw_target.split() and raw_target.split()[-1] in _FILE_EXTENSION_WORDS and len(raw_target.split()) > 1)
        if not (has_scope or has_file_marker or bare_extension):
            return None
        target, removable_only, drive_scope, scope = _extract_file_scope(raw_target)
        entities = _parse_file_target(target)
        entities.update(_file_scope_entities(removable_only, drive_scope, scope))
        record_type = entities["record_type"]
        name = "search_folder" if record_type == "folder" else "search_file"
        label = "pasta " if record_type == "folder" else ("arquivo " if record_type == "file" else "")
        canonical = f"pesquisar {label}{entities['query'] or 'arquivos'}{_scope_suffix(removable_only, drive_scope, scope)}"
        return _result(name, "file", canonical, text, entities=entities, confidence=.86)
    return None


def _parse_app_request(command: str, text: str) -> Intent | None:
    browser_all = re.match(
        r"^(?:close|shut|fecha|feche|fechar)\s+(?:all\s+(?:the\s+)?|todas?\s+(?:as\s+)?)?"
        r"(?:browser\s+windows?|janelas?\s+(?:do\s+)?(?:browser|navegador))$",
        command,
    )
    if browser_all:
        return _result("close_browser_windows", "application", "fechar todas as janelas do navegador", text, app="browser", entities={"all_windows": True}, confidence=.95)

    if re.match(r"^(?:close|shut|fecha|feche|fechar)\s+(?:only\s+)?(?:the\s+)?(?:current|active)\s+window$|^(?:fecha|feche|fechar)\s+(?:somente\s+)?(?:a\s+)?janela\s+atual$", command):
        return _result("close_current_window", "application", "fechar janela atual", text, entities={"current_window": True}, confidence=.92)

    close_all_app = re.match(r"^(?:close|shut|fecha|feche|fechar)\s+(?:all\s+(?:the\s+)?|todas?\s+(?:as\s+)?)windows?\s+(?:of\s+)?(.+)$|^(?:fecha|feche|fechar)\s+todas?\s+as\s+janelas\s+(?:do|da)\s+(.+)$", command)
    if close_all_app:
        target = (close_all_app.group(1) or close_all_app.group(2) or "").strip()
        app = APP_ALIASES.get(target)
        if app:
            return _result("close_window", "application", f"fechar todas as janelas do {app}", text, app=app, entities={"application": app, "all_windows": True}, confidence=.92)

    bring_to_front = re.match(r"^(?:bring|traz|traga|trazer)\s+(?:(?:the|o|a)\s+)?(.+?)\s+(?:to the front|forward|para frente)$", command)
    if bring_to_front:
        app = APP_ALIASES.get(bring_to_front.group(1).strip())
        if app:
            return _result("focus_app", "application", f"trazer {app} para frente", text, app=app, entities={"application": app}, confidence=.93)

    modes = (
        ("terminate_app", r"^(?:terminate|kill|end process|exit|encerra|encerre|encerrar|finaliza|finalize)\s+(?:the\s+)?(?:process\s+(?:of\s+)?)?(.+)$"),
        ("minimize_app", r"^(?:minimize|minimise|minimiza|minimizar|minimize o|minimiza o|minimize a|minimiza a)\s+(.+)$"),
        ("maximize_app", r"^(?:maximize|maximise|maximiza|maximizar|maximize o|maximiza o|maximize a|maximiza a)\s+(.+)$"),
        ("focus_app", r"^(?:bring to front|bring forward|switch to|focus|alternar para|alterna para|alternar|traz para frente|trazer|coloca em primeiro plano)\s+(.+)$"),
        ("close_window", r"^(?:close|shut|quit|fecha|feche|fechar|encerra a janela de)\s+(.+)$"),
        ("open_app", r"^(?:open(?: up)?|launch|start|run|fire up|bring up|pull up|get|abro|abre|abrir|abra|inicia|iniciar|execute|executa|rode|rodar|liga|ligar|comece|comeca|comecar|opening|launching|starting|abrindo|iniciando)\s+(.+)$"),
    )
    for operation, pattern in modes:
        match = re.match(pattern, command)
        if not match:
            continue
        target = match.group(1).strip()
        target = re.sub(r"^(?:(?:the|o|a)\s+)?(?:app|application|aplicativo|program|programa)\s+(?:do\s+|of\s+)?", "", target)
        target = re.sub(r"^(?:(?:the|a|o)\s+)?(?:window|janela)\s+(?:of\s+|do\s+|da\s+)?", "", target)
        target = re.sub(r"\s+(?:app|application|aplicativo|program|programa|window|janela)$", "", target)
        target = re.sub(r"^(?:the|o|a|my|meu|minha)\s+", "", target)
        app = APP_ALIASES.get(target)
        if app is None:
            # S? promove um nome desconhecido a aplicativo quando h? registro
            # correspondente no ?ndice; frases como "start playing music"
            # continuam dispon?veis para o parser de m?dia.
            indexed = search_indexed_applications(target, limit=1)
            if not indexed:
                continue
            app = target
        canonical = {
            "open_app": f"abrir {app}",
            "close_window": f"fechar janela {app}",
            "terminate_app": f"encerrar {app}",
            "minimize_app": f"minimizar {app}",
            "maximize_app": f"maximizar {app}",
            "focus_app": f"trazer {app} para frente",
        }[operation]
        return _result(operation, "application", canonical, text, app=app, entities={"application": app}, confidence=.92)
    return None


def _parse_single(text: str) -> Intent:
    raw = text.strip()
    had_question_mark = raw.endswith("?")
    plain = _plain(raw)
    plain = re.sub(r"\s+", " ", plain)
    plain = re.sub(r"[.!?,;:]+$", "", plain)
    if not plain:
        return Intent("unknown", "other", language=_language(raw), reason="empty")

    preference = _parse_preference(raw, plain)
    if preference:
        return preference

    file_intent = _parse_file_request(raw, plain)
    if file_intent:
        return file_intent

    # Menções em frases declarativas expressam assunto/preferência, não ação.
    statement = re.search(
        r"\b(eu gosto de|eu adoro|eu curto|eu costumo|eu geralmente|"
        r"i like|i usually|i often|i enjoy|i love|i prefer)\b",
        plain,
    )
    suggestion = re.search(
        r"\b(seria legal|seria bom|seria interessante|would be nice|"
        r"it would be cool|it would be nice|maybe we could)\b",
        plain,
    )
    if statement:
        app = "spotify" if "spotify" in plain else None
        topic = "music_on_spotify" if app == "spotify" and re.search(r"\b(musica|music|ouvir|listen)\b", plain) else app
        return Intent("statement", "conversation", app, {"topic": topic}, _language(raw), .96, reason="preference_or_habit")
    if suggestion:
        app = "spotify" if "spotify" in plain else None
        return Intent("suggestion", "conversation", app, language=_language(raw), confidence=.9, reason="non_direct_suggestion")

    # Perguntas e hipóteses não executam ações. Pedidos educados, como
    # "can you open", continuam sendo ordens implícitas.
    hypothetical = re.search(r"\b(estou pensando em|estava pensando em|talvez eu|talvez eu esteja|i am thinking of|i'm thinking of|maybe i will|maybe i should|i might)\b", plain)
    question = re.match(r"^(o que|qual|como|por que|quem|onde|quando|what|which|how|why|who|where|when|is|are|do|does|did)\b", plain)
    question = question or (had_question_mark and not re.match(r"^(can you|could you|would you|voce pode|poderia)\b", plain))
    if hypothetical:
        return Intent("hypothetical", "conversation", language=_language(raw), confidence=.96, reason="hypothetical_language")
    volume_intent = _parse_volume_request(raw, plain)
    if volume_intent:
        return volume_intent
    if question and not re.search(r"\b(pode|poderia|consegue|can you|could you|would you|can we|could we|tem como|da pra|da para)\b", plain):
        return Intent("question", "conversation", language=_language(raw), confidence=.93, reason="question_form")

    negated = re.search(r"\b(nao|nunca|sem|don't|do not|never|not)\b", plain)
    if negated and re.search(r"\b(abro|abra|abrir|abre|toque|tocar|coloca|play|open|launch|search|pesquise|pesquisar|pause|stop|pausar|pausa|skip|pula|resume|continue|mute|unmute|silence|mutar|desmutar)\b", plain):
        # O contraste limita a negação à reprodução: abrir o aplicativo continua
        # sendo uma ação explícita e independente.
        contrast = re.search(r"\b(mas|but)\b", plain)
        if contrast and re.search(r"\b(nao|don't|do not|not)\b.*\b(toca|toque|tocar|play|reproduza|reproduzir)\b", plain[contrast.end():]):
            opening = _parse_single(raw[:contrast.start()])
            if opening.intent == "open_app":
                entities = dict(opening.entities)
                entities["playback"] = False
                return Intent(opening.intent, opening.category, opening.application, entities, opening.language, opening.confidence, False, True, opening.canonical_command, reason="playback_explicitly_disabled")
        return Intent("negated_action", "conversation", language=_language(raw), confidence=.96, reason="negation")

    # Remova marcadores de cortesia/solicitação para reconhecer enunciados
    # informais e elípticos sem alterar as entidades capturadas do original.
    command = re.sub(r"^(?:hey jarvis[, ]*|jarvis[, ]*)", "", plain)
    command = re.sub(r"^(?:(?:por favor|por gentileza|please)\s+)+", "", command)
    command = re.sub(
        r"^(?:would you mind|(?:could|can|would) you(?: please)?|(?:could|can) we|"
        r"voce consegue|consegue|"
        r"voce pode|voces podem|pode|poderia|tem como|da para|da pra|"
        r"quero que voce|eu quero que voce|eu queria|queria|quero|eu quero|gostaria de|"
        r"i want you to|i want to|i need you to|i need to|i would like you to|"
        r"i would like to|i'd like you to|i'd like to|i'd love you to|"
        r"i'd love to|i need|me|please)\s+",
        "",
        command,
    )
    command = re.sub(r"^(?:ai|por favor|pra mim)\s+", "", command)
    command = re.sub(r"^(?:the|o|a|um|uma)\s+", "", command)

    app_intent = _parse_app_request(command, raw)
    if app_intent:
        return app_intent

    music_control = _parse_music_control(command, raw)
    if music_control:
        return music_control

    # Media: query is retained from the user's original text when possible.
    match = re.match(r"^(?:open|launch|start|abro|abre|abrir|abra)\s+(?:the\s+|o\s+|a\s+)?spotify(?:\s+app)?(?:\s+(?:(?:and|e)\s+)?(?:play|listen to|toque|toca|coloca)\s+(.+))?$", command)
    if match:
        query = (match.group(1) or "").strip()
        if query:
            query = re.sub(r"^(?:some music|music|a music|musica|alguma coisa|algo)\s+", "", query)
            if query in {"a song", "song", "some music", "something", "anything", "a musica", "uma musica", "alguma musica"}:
                return Intent("play_music", "music", "spotify", entities={}, language=_language(raw), confidence=.82, requires_clarification=True, is_action=True, reason="missing_track")
            return _result("play_song", "music", f"toque {query} no spotify", raw, app="spotify", entities={"query": query}, confidence=.91)
        return _result("open_app", "application", "abrir spotify", raw, app="spotify", confidence=.97)

    if re.search(r"\b(ouvir musica|escutar musica|coloca(?:r)? (?:alguma coisa|algo|uma musica)? ?(?:para )?tocar|play something|put some music on|listen to music|play music)\b", command):
        # Intenção explícita, mas falta plataforma ou título: não inventar alvo.
        return Intent("play_music", "music", entities={}, language=_language(raw), confidence=.82, requires_clarification=True, is_action=True, reason="missing_track_or_platform")

    match = re.match(r"^(?:play|listen to|put on|toca|toque|coloca|coloque)\s+(.+?)(?:\s+(?:on|in|no|na)\s+(spotify|youtube))?$", command)
    if match:
        query, platform = _preserve_media_query(raw, match.group(1).strip()), match.group(2)
        query_plain = _plain(query)
        if query_plain in {"something", "anything", "a song", "song", "some music", "music", "alguma coisa", "algo", "uma musica", "a musica", "alguma musica", "musica"}:
            needs_track = query_plain in {"something", "anything", "a song", "song", "alguma coisa", "algo", "uma musica", "a musica", "alguma musica"}
            return Intent("play_music", "music", platform, language=_language(raw), confidence=.8, requires_clarification=needs_track or not bool(platform), is_action=True, canonical_command="continuar musica" if platform == "spotify" and not needs_track else None, reason="missing_track" if needs_track else "generic_track")
        if platform:
            app = "spotify" if platform == "spotify" else "youtube"
            verb = "toque" if app == "spotify" else "assista"
            prep = "no" if app == "spotify" else "no"
            return _result("play_song" if app == "spotify" else "play_video", "music" if app == "spotify" else "video", f"{verb} {query} {prep} {app}", raw, app=app, entities={"query": query}, confidence=.88)
        if query:
            return Intent("play_song", "music", entities={"query": query}, language=_language(raw), confidence=.76, requires_clarification=True, is_action=True, reason="missing_platform")

    # Abrir apps conhecidos, conservando a normalização/execução legada.
    if re.match(r"^(?:shut down|shutdown|power off|turn off|desligar|desligue|desliga)\s+(?:(?:my|the|o|a|meu|minha)\s+)?(?:pc|computer|computador)$", command):
        return _result("shutdown_system", "system", "desligar computador", raw, confidence=.96)
    if re.match(r"^(?:restart|reboot|reiniciar|reinicie|reinicia)\s+(?:(?:my|the|o|a|meu|minha)\s+)?(?:pc|computer|computador)$", command):
        return _result("restart_system", "system", "reiniciar computador", raw, confidence=.96)

    apps = APP_ALIASES
    open_match = re.match(
        r"^(?:open(?: up)?|launch|start|run|fire up|bring up|pull up|get|"
        r"abro|abre|abrir|abra|inicia|iniciar|execute|executa|rode|rodar|liga|ligar|comece|comeca|comecar)\s+"
        r"(?:the\s+|o\s+|a\s+)?(.+?)(?:\s+(?:running|open|opened|aberto|aberta|abertos|abertas))?$",
        command,
    )
    if not open_match:
        open_match = re.match(r"^(?:opening|launching|starting|running|abrindo|iniciando|inicie)\s+(?:the\s+|o\s+|a\s+)?(.+)$", command)
    if open_match:
        target = open_match.group(1).strip()
        target = re.sub(r"^(?:ai|pra mim)\s+", "", target)
        target = re.sub(r"^(?:the|o|a|um|uma)\s+", "", target)
        target = re.sub(r"\s+(?:for me|please|para mim|ai)$", "", target)
        target = re.sub(r"^(?:(?:o\s+)?app do|(?:o\s+)?aplicativo do|aplicativo|app)\s+", "", target)
        app = apps.get(target)
        if app:
            return _result("open_app", "application", f"abrir {app}", raw, app=app, entities={"application": app}, confidence=.96)

    match = re.match(r"^(?:search|pesquise|pesquisar|pesquisa|procure|buscar|busque)\s+(?:(?:for|por)\s+)?(.+?)\s+(?:on|in|no|na)\s+(google|youtube|spotify)$", command)
    if match:
        query, app = match.group(1).strip(), match.group(2)
        canonical = f"pesquise no {app} {query}"
        return _result("search", "search", canonical, raw, app=app, entities={"query": query}, confidence=.9)

    match = re.match(r"^(?:search|look up|google|pesquise|pesquisar|pesquisa|procure|buscar|busque)\s+(.+)$", command)
    if match:
        query = match.group(1).strip()
        if query not in {"for", "something", "anything", "alguma coisa", "algo"}:
            return _result("web_search", "search", f"pesquise {query} na internet", raw, app="browser", entities={"query": query}, confidence=.82)

    return Intent("unknown", "other", language=_language(raw), reason="no_supported_pattern")


def interpret(text: str) -> Intent:
    """Interpreta uma frase ou uma sequência curta de ações suportadas."""
    if not isinstance(text, str):
        return Intent("unknown", "other", reason="invalid_input")
    plain_text = re.sub(r"\s+", " ", _plain(text).strip())
    open_drive_search = re.match(
        r"^(?:abra|abro|abrir|open)\s+(?:(?:o|a|the)\s+)?(?:(?:meu|minha|my)\s+)?(?:pen\s*drive|pendrive|usb|unidade removivel|disco removivel|dispositivo movel|dispositivo removivel)s?\s+"
        r"(?:e|and|then)\s+(?:pesquise|procure|encontre|search|find)\s+(?:por|for)?\s*(.+?)\s*[.!?]*$",
        plain_text,
        re.IGNORECASE,
    )
    if open_drive_search:
        target, removable_only, drive, scope = _extract_file_scope(open_drive_search.group(1).strip())
        file_entities = _parse_file_target(target)
        file_entities.update(_file_scope_entities(True, drive, "removable"))
        open_drive = _result(
            "open_folder", "file", "abrir pendrive", text,
            entities={"query": "", "name": "", "filename": "", "record_type": "folder", "result_type": "folder", "scope": "removable", "drive": None, "removable_only": True, "open_drive": True}, confidence=.94,
        )
        search = _result(
            "search_folder" if file_entities["record_type"] == "folder" else "search_file", "file",
            f"pesquisar {file_entities['query']} no pendrive", text,
            entities=file_entities, confidence=.9,
        )
        return Intent("sequence", "sequence", language=_language(text), confidence=.9, is_action=True, actions=(open_drive, search))
    removable_sequence = re.match(
        r"^(?:procura|procure|pesquise|pesquisar|encontre|find|search)\s+"
        r"(?:no|na|em|on|in)\s+(?:(?:meu|minha|my|the)\s+)?"
        r"(?:pendrive|usb|unidade removivel|disco removivel|removable drive)s?\s+"
        r"(?:e|and|then)\s+(?:abra|abrir|open)\s+(?:o|a|the)?\s*(.+?)\s*[.!?]*$",
        plain_text,
        re.IGNORECASE,
    )
    if removable_sequence:
        target = removable_sequence.group(1).strip()
        target, removable_only, drive, scope = _extract_file_scope(target)
        file_entities = _parse_file_target(target)
        file_entities.update(_file_scope_entities(True, drive, "removable"))
        file_query = file_entities["query"]
        file_name = file_entities["name"] or file_query
        record_type = file_entities["record_type"] or "file"
        search = _result(
            "search_folder" if record_type == "folder" else "search_file",
            "file",
            f"pesquisar {file_query} no pendrive",
            text,
            entities=file_entities,
            confidence=.94,
        )
        open_intent = _result(
            "open_folder" if record_type == "folder" else "open_file",
            "file",
            f"abrir {file_query}",
            text,
            entities={**file_entities, "name": file_name, "use_previous_search": True},
            confidence=.9,
        )
        return Intent("sequence", "sequence", language=_language(text), confidence=.9, is_action=True, actions=(search, open_intent))
    if re.match(
        r"^(?:pesquise|pesquisar|procura|procure|procurar|encontre|encontrar|find|search)\s+(.+?)(?:\s*,?\s+mas\s+(?:nao|n??o)\s+abra|\s*,?\s+sem\s+abrir)$",
        plain_text,
    ):
        return _parse_single(text)
    contrast = re.search(r"\b(mas|but)\b.*\b(nao|don't|do not|not)\b.*\b(toca|toque|tocar|play|reproduza|reproduzir)\b", _plain(text), re.IGNORECASE)
    if contrast:
        return _parse_single(text)
    if re.match(r"^\s*(?:nao|não)\s+abra\b.*\b(?:mostre|mostrar)\b.*\bcaminho\b", text, re.IGNORECASE):
        return _parse_single(text)
    chunks = re.split(r"\s*(?:,|;|\b(?:e depois|and then|then)\b)\s*|\s+(?:e|and)\s+(?=(?:abre|abrir|abra|open|launch|start|toque|toca|play|pesquise|pesquisa|procure|mostre|mostra|onde|search)\b)", text.strip(), flags=re.IGNORECASE)
    if len(chunks) > 1:
        parsed = [_parse_single(part) for part in chunks]
        for index, action in enumerate(parsed):
            if action.category != "file" or action.intent not in {"open_file", "open_folder"} or not index:
                continue
            previous_search = next(
                (
                    candidate
                    for candidate in reversed(parsed[:index])
                    if candidate.category == "file" and candidate.intent in {"search_file", "search_folder"}
                ),
                None,
            )
            if previous_search is None:
                continue
            previous_entities = previous_search.entities
            current_entities = dict(action.entities)
            previous_name = previous_entities.get("filename") or previous_entities.get("query") or ""
            current_name = current_entities.get("filename") or current_entities.get("query") or ""
            is_reference = bool(current_entities.get("reference"))
            if not is_reference and _plain(str(previous_name)) != _plain(str(current_name)):
                continue
            if not current_entities.get("scope") and not current_entities.get("drive") and not current_entities.get("removable_only"):
                for key in ("scope", "drive", "removable_only"):
                    if key in previous_entities:
                        current_entities[key] = previous_entities[key]
            for key in ("extension", "record_type", "result_type", "name", "filename"):
                if key not in current_entities or current_entities[key] is None:
                    if key in previous_entities:
                        current_entities[key] = previous_entities[key]
            current_entities["use_previous_search"] = True
            parsed[index] = Intent(
                action.intent,
                action.category,
                action.application,
                current_entities,
                action.language,
                action.confidence,
                action.requires_clarification,
                action.is_action,
                action.canonical_command,
                action.actions,
                action.reason,
            )
        # Um app mencionado anteriormente no mesmo pedido pode resolver o
        # destino da ação de mídia sem consultar contexto externo.
        for index, action in enumerate(parsed):
            if action.reason == "missing_platform" and index:
                app = parsed[index - 1].application
                if app in {"spotify", "youtube"} and action.entities.get("query") not in {"something", "anything", "a song", "some music", "music", "alguma coisa", "algo", "uma musica", "musica"}:
                    query = action.entities.get("query", "")
                    verb = "toque" if app == "spotify" else "assista"
                    parsed[index] = _result(
                        "play_song" if app == "spotify" else "play_video",
                        "music" if app == "spotify" else "video",
                        f"{verb} {query} no {app}", text, app=app,
                        entities={"query": query}, confidence=.86,
                    )
            elif action.requires_clarification and action.reason in {"missing_track", "generic_track"} and index:
                app = parsed[index - 1].application
                if app in {"spotify", "youtube"}:
                    parsed[index] = Intent(
                        action.intent, action.category, app, dict(action.entities),
                        action.language, action.confidence, True, action.is_action,
                        action.canonical_command, action.actions, action.reason,
                    )
        actions = tuple(parsed)
        if all(action.is_action and not action.requires_clarification and action.canonical_command for action in actions):
            return Intent("sequence", "sequence", language=_language(text), confidence=min(a.confidence for a in actions), is_action=True, actions=actions)
        return Intent("sequence", "sequence", language=_language(text), confidence=.3, requires_clarification=True, is_action=True, actions=actions, reason="ambiguous_sequence")
    return _parse_single(text)


class ConversationContext:
    """Contexto recente por conversa, limitado e sem inferência silenciosa."""

    def __init__(self, max_items: int = 8, ttl_seconds: float = 1800, clock=time.monotonic):
        self.max_items = max_items
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._last_activity = clock()
        self.recent: list[Intent] = []
        self.pending: Intent | None = None
        self.music_active = False
        self.last_application: str | None = None
        self.last_topic: str | None = None
        self.last_action: Intent | None = None
        self.active_task_id: str | None = None
        self.references: list[dict[str, str]] = []
        self.corrections: list[str] = []
        self.expired_task_id: str | None = None

    def expire_if_stale(self, now: float | None = None) -> bool:
        now = self._clock() if now is None else now
        if now - self._last_activity < self.ttl_seconds:
            return False
        expired_task_id = self.active_task_id
        self.clear()
        self.expired_task_id = expired_task_id
        self._last_activity = now
        return True

    def clear(self) -> None:
        self.recent.clear()
        self.pending = None
        self.music_active = False
        self.last_application = None
        self.last_topic = None
        self.last_action = None
        self.active_task_id = None
        self.references.clear()
        self.corrections.clear()
        self.expired_task_id = None
        self._last_activity = self._clock()

    def set_active_task(self, task_id: str | None) -> None:
        self.active_task_id = task_id
        self._last_activity = self._clock()

    def ask(self, intent: Intent) -> None:
        """Guarda apenas a intenção incompleta que motivou um esclarecimento."""
        self.pending = intent if intent.is_action and intent.requires_clarification else None

    def remember(self, intent: Intent) -> None:
        if intent.is_action and not intent.requires_clarification:
            self.recent.append(intent)
            del self.recent[:-self.max_items]
            self.last_action = intent
            self.pending = None
            if intent.application:
                self.last_application = intent.application
            for name, value in intent.entities.items():
                if isinstance(value, (str, int, float)):
                    self.references.append({"name": name, "value": str(value)})
            del self.references[:-self.max_items]
            if intent.category == "music":
                if intent.intent in {"play_song", "resume_music", "play_music"}:
                    self.music_active = True
                elif intent.intent == "pause_music":
                    self.music_active = False
        elif intent.application:
            self.last_application = intent.application

    def resolve(self, text: str) -> Intent:
        self.expire_if_stale()
        self._last_activity = self._clock()
        plain = re.sub(r"\s+", " ", re.sub(r"[.!?,;:]+", " ", _plain(text).strip())).strip()
        if plain in {"spotify", "the spotify", "o spotify"}:
            if self.pending and self.pending.is_action:
                pending = self.pending
                if pending.reason == "missing_platform":
                    query = pending.entities.get("query", "")
                    return Intent("play_song", "music", "spotify", {"query": query}, _language(text), .88, False, True, f"toque {query} no spotify", reason="context_platform")
                if pending.category == "music" and pending.reason in {"missing_track", "generic_track", "missing_track_or_platform"}:
                    return Intent("play_music", "music", "spotify", {}, _language(text), .84, True, True, reason="missing_track")
            return Intent("ambiguous_app_mention", "application", "spotify", language=_language(text), confidence=.55, requires_clarification=True, reason="app_mention_no_action")

        if plain in {"abre novamente o aplicativo", "abra novamente o aplicativo", "open the app again", "open it again", "reopen the app", "abre novamente"}:
            if self.last_application:
                app = self.last_application
                return _result("open_app", "application", f"abrir {app}", text, app=app, entities={"application": app}, confidence=.82)
            return Intent("open_app", "application", language=_language(text), confidence=.4, requires_clarification=True, is_action=True, reason="missing_app_context")

        # Uma declaração ou pergunta continua sendo conversa mesmo quando há
        # uma escolha de música pendente; não a capture como título da faixa.
        conversational = _parse_single(text)
        contextual_phrases = {
            "faz novamente", "do that again", "same thing", "agora faz a mesma coisa",
            "nao era isso", "nao foi isso", "i didnt mean that", "that's not what i meant",
            "desfaz", "undo", "forget that", "esquece isso", "nao a outra musica",
            "nao outra musica", "nao a outra", "nao o outro", "no the other song",
            "no the other one", "not the other song", "faz diferente", "do it differently",
            "not that way", "cancela essa parte", "cancel this part", "cancel that part",
            "continua de onde parou", "continue where you left off", "continue from where you stopped",
        }
        if conversational.intent in {"statement", "suggestion", "hypothetical", "question", "negated_action"} and plain not in contextual_phrases:
            if conversational.application:
                self.last_application = conversational.application
                self.last_topic = conversational.entities.get("topic") or conversational.application
            return conversational

        if plain in {"a proxima", "proxima", "next", "the next one", "next one", "proxima musica", "next song", "next track"}:
            if self.music_active:
                return _result("next_track", "music", "proxima musica", text, app="spotify", confidence=.8)
            return Intent("next_track", "music", "spotify", language=_language(text), confidence=.4, requires_clarification=True, is_action=True, reason="no_music_context")
        if plain in {"pode parar", "pode parar a musica", "para", "parar", "stop", "stop it", "you can stop"}:
            if self.music_active:
                return _result("pause_music", "music", "pausar musica", text, app="spotify", confidence=.82)
            return Intent("pause_music", "music", "spotify", language=_language(text), confidence=.4, requires_clarification=True, is_action=True, reason="no_music_context")

        if plain in {"faz diferente", "do it differently", "not that way", "nao era isso", "nao foi isso", "i didnt mean that", "that's not what i meant", "nao a outra", "nao o outro", "the other one", "the other one instead"}:
            self.corrections.append(text)
            return Intent("correction", "conversation", language=_language(text), confidence=.85, requires_clarification=True, reason="correction_needs_detail")
        if plain in {"cancela essa parte", "cancele essa parte", "cancela isso", "cancel this part", "cancel that part"}:
            return Intent("cancel_task", "task", language=_language(text), confidence=.9, reason="cancel_active_task")
        if plain in {"continua de onde parou", "continue where you left off", "continue from where you stopped"} and self.active_task_id:
            return Intent("resume_task", "task", language=_language(text), confidence=.85, reason="resume_active_task")

        if self.pending and self.pending.reason in {"missing_track", "generic_track"}:
            if plain and plain not in {"spotify", "youtube", "youtube music"}:
                app = self.pending.application or self.last_application
                if app in {"spotify", "youtube"}:
                    verb, prep = ("toque", "no") if app == "spotify" else ("assista", "no")
                    intent_name = "play_song" if app == "spotify" else "play_video"
                    return _result(intent_name, "music", f"{verb} {text.strip()} {prep} {app}", text, app=app, entities={"query": text.strip()}, confidence=.84)
                self.pending = Intent("play_song", "music", entities={"query": text.strip()}, language=_language(text), confidence=.5, requires_clarification=True, is_action=True, reason="missing_platform")
                return Intent("play_song", "music", entities={"query": text.strip()}, language=_language(text), confidence=.5, requires_clarification=True, is_action=True, reason="missing_platform")
        if plain in {"nao era isso", "nao foi isso", "i didnt mean that", "that's not what i meant"}:
            self.corrections.append(text)
            return Intent("correction", "conversation", language=_language(text), confidence=.9, requires_clarification=True, reason="ask_what_to_correct")
        if plain in {"eu quis dizer o spotify", "eu quis dizer spotify", "i meant spotify"}:
            if self.recent and self.recent[-1].category == "music":
                previous = self.recent[-1]
                entities = dict(previous.entities)
                query = entities.get("query")
                command = f"toque {query} no spotify" if query else "continuar musica"
                return Intent("play_song" if query else "resume_music", "music", "spotify", entities, _language(text), .87, False, True, command, reason="platform_correction")
            return Intent("correction", "conversation", language=_language(text), requires_clarification=True, reason="no_music_context")
        if plain in {"nao a outra musica", "nao outra musica", "no the other song", "not the other song"}:
            self.corrections.append(text)
            return Intent("correction", "conversation", language=_language(text), requires_clarification=True, reason="ambiguous_alternative")
        if plain in {"desfaz", "undo", "forget that", "esquece isso"}:
            return Intent("undo", "conversation", language=_language(text), confidence=.9, requires_clarification=True, reason="no_undo_handler")
        if plain in {"faz novamente", "do that again", "same thing", "agora faz a mesma coisa"}:
            if self.recent:
                previous = self.recent[-1]
                return Intent(previous.intent, previous.category, previous.application, dict(previous.entities), previous.language, .75, previous.requires_clarification, True, previous.canonical_command, previous.actions, "context_repeat")
            return Intent("repeat", "conversation", language=_language(text), requires_clarification=True, reason="no_recent_action")
        if plain in {"abre ele", "open it", "fecha isso", "close that", "coloca outra", "play another", "nao o outro", "no the other one"}:
            return Intent("contextual_reference", "conversation", language=_language(text), confidence=.35, requires_clarification=True, reason="ambiguous_reference")
        result = interpret(text)
        if result.intent == "statement" and result.application:
            self.last_application = result.application
            self.last_topic = "music" if "musica" in plain or "music" in plain else result.application
        if result.is_action and result.requires_clarification:
            self.ask(result)
        return result
