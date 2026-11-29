"""Despacho local de intenções sem dependência de modelos ou rede."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from . import app_manager
from .file_context import FileSearchContext
from .file_search import FileSearchEngine
from .intents import Intent, interpret
from .unidades import detect_drives
from .volume import (
    AudioControlError,
    ajustar_volume,
    definir_volume,
    falar_volume,
    mutar_volume,
    desmutar_volume,
)


logger = logging.getLogger(__name__)
FILE_CONTEXT = FileSearchContext()
EXECUTABLE_EXTENSIONS = {".exe", ".com", ".bat", ".cmd", ".ps1", ".msi", ".scr"}


def _drive_available(path: Path) -> bool:
    anchor = path.anchor
    return bool(anchor) and Path(anchor).exists() if os.name == "nt" else path.exists()


def _format_search(results, *, query: str, locate: bool = False) -> str:
    if not results:
        return f"Pesquisa concluida: nao encontrei resultados para {query or 'essa pesquisa'}."
    lines = [f"Encontrei {len(results)} resultado(s) para {query or 'a pesquisa'}:"]
    for index, result in enumerate(results, 1):
        lines.append(f"{index}. {result.name} — {result.path}")
    if locate:
        return "\n".join(lines)
    return "\n".join(lines) + "\nDiga qual resultado quer abrir."


def _execute_file_intent(intent: Intent, *, file_context: FileSearchContext | None = None):
    file_context = file_context or FILE_CONTEXT
    if intent.requires_clarification:
        return "Preciso de mais detalhes para pesquisar ou abrir esse arquivo com seguranca."
    if intent.intent == "cancel_file":
        file_context.clear()
        return "Operação de arquivo cancelada."
    if intent.intent in {"list_drives", "list_removable_drives"}:
        drives = detect_drives()
        if intent.intent == "list_removable_drives":
            drives = tuple(drive for drive in drives if drive.removable)
        if not drives:
            return "Não encontrei unidades disponíveis."
        return "\n".join(
            f"{drive.letter} {drive.label or 'sem nome'} ({drive.drive_type}, {'disponível' if drive.available else 'indisponível'})"
            for drive in drives
        )

    engine = FileSearchEngine()
    if intent.intent == "list_files":
        results = engine.search(record_type="file", limit=20)
        file_context.remember("arquivos", results)
        return _format_search(results, query="arquivos")

    if intent.intent in {"search_file", "search_folder", "locate_file"}:
        entities = intent.entities
        if intent.intent == "locate_file" and entities.get("reference"):
            result = file_context.select(entities["reference"])
            if result is None:
                return "Não consegui identificar um resultado recente para localizar."
            return f"O caminho é {result.path}."
        query = entities.get("name") or entities.get("query") or ""
        context_key = entities.get("filename") or entities.get("query") or query
        record_type = entities.get("record_type") or ("folder" if intent.intent == "search_folder" else None)
        results = engine.search(
            query,
            extension=entities.get("extension"),
            drive=entities.get("drive"),
            record_type=record_type,
            removable_only=bool(entities.get("removable_only")),
        )
        file_context.remember(
            context_key,
            results,
            scope=entities.get("scope"),
            extension=entities.get("extension"),
            record_type=record_type,
            drive=entities.get("drive"),
            removable_only=bool(entities.get("removable_only")),
        )
        return _format_search(results, query=query, locate=intent.intent == "locate_file")

    if intent.intent in {"open_file", "open_folder"}:
        entities = intent.entities
        if intent.intent == "open_folder" and entities.get("open_drive"):
            drives = tuple(item for item in detect_drives() if item.removable and item.available)
            if not drives:
                return "NÃ£o encontrei uma unidade removÃ­vel disponÃ­vel para abrir."
            if len(drives) > 1:
                options = ", ".join(f"{item.letter} ({item.label or 'sem nome'})" for item in drives)
                return f"Encontrei mais de uma unidade removÃ­vel: {options}. Informe a letra da unidade."
            drive_path = Path(f"{drives[0].letter}\\")
            if not _drive_available(drive_path):
                return f"A unidade {drives[0].letter} ficou indisponÃ­vel antes da abertura."
            try:
                os.startfile(str(drive_path))
            except (AttributeError, OSError):
                logger.exception("Falha ao abrir unidade removivel: %s", drive_path)
                return f"NÃ£o consegui abrir a unidade {drives[0].letter}."
            return f"Acesso solicitado Ã  unidade {drives[0].letter}."
        reference = entities.get("reference")
        result = file_context.select(reference) if reference else None
        if reference and result is None:
            if file_context.session is None:
                return "Não há uma pesquisa recente válida para selecionar esse resultado."
            return "Não consegui identificar esse resultado. Escolha uma posição válida da pesquisa atual."
        query = entities.get("name") or entities.get("query") or ""
        context_key = entities.get("filename") or entities.get("query") or query
        if result is None and context_key:
            scope = entities.get("scope")
            previous = file_context.results_for_query(
                context_key,
                scope=scope,
                extension=entities.get("extension"),
                record_type=entities.get("record_type") or ("folder" if intent.intent == "open_folder" else "file"),
                drive=entities.get("drive"),
                removable_only=bool(entities.get("removable_only")) if scope or entities.get("drive") else None,
            )
            if previous is not None:
                if not previous and entities.get("use_previous_search"):
                    return "Abertura nao realizada: a pesquisa anterior nao retornou um resultado disponivel."
                if len(previous) != 1:
                    return _format_search(previous, query=context_key)
                result = previous[0]
        if result is None and entities.get("use_previous_search"):
            return "Abertura nao realizada: a pesquisa anterior nao retornou um resultado disponivel."
        if result is None:
            results = engine.search(
                query,
                extension=entities.get("extension"),
                record_type=entities.get("record_type") or ("folder" if intent.intent == "open_folder" else "file"),
                drive=entities.get("drive"),
                removable_only=bool(entities.get("removable_only")),
            )
            file_context.remember(
                context_key,
                results,
                scope=entities.get("scope"),
                extension=entities.get("extension"),
                record_type=entities.get("record_type") or ("folder" if intent.intent == "open_folder" else "file"),
                drive=entities.get("drive"),
                removable_only=bool(entities.get("removable_only")),
            )
            if len(results) != 1:
                return _format_search(results, query=context_key)
            result = results[0]
        path = Path(result.path)
        if not path.exists() or not _drive_available(path):
            return f"O resultado selecionado está indisponível: {path}."
        if path.suffix.casefold() in EXECUTABLE_EXTENSIONS and not entities.get("authorized"):
            return f"Encontrei {path}, mas executar esse tipo de arquivo exige autorização específica."
        try:
            os.startfile(str(path))
        except (AttributeError, OSError) as error:
            logger.exception("Falha ao abrir caminho selecionado: %s", path)
            return f"Não consegui abrir {path}: verifique a associação ou a permissão."
        return f"Abertura solicitada para {path}."
    return None


def executar_intencao_local(intent: Intent, *, perfil="privado"):
    """Executa apenas categorias locais conhecidas; retorna None para outros domínios."""
    if intent.category == "file":
        return _execute_file_intent(intent) or "Nao consegui executar essa operacao local de arquivo."
    if intent.category not in {"volume", "application"}:
        return None
    if intent.requires_clarification:
        if intent.reason == "volume_out_of_range":
            return "O volume precisa ficar entre 0 e 100. Qual valor você quer usar?"
        if intent.category == "volume":
            return "Não entendi a operação de volume. Você quer definir, aumentar, diminuir, silenciar ou reativar o som?"
        return "Preciso saber qual aplicativo você quer controlar."

    if intent.category == "volume":
        try:
            if intent.intent == "get_volume":
                return falar_volume()
            if intent.intent == "set_volume":
                return definir_volume(intent.entities["value"])
            if intent.intent == "adjust_volume":
                return ajustar_volume(intent.entities["delta"])
            if intent.intent == "mute_volume":
                return mutar_volume()
            if intent.intent == "unmute_volume":
                return desmutar_volume()
            return "Não reconheci essa operação de volume."
        except AudioControlError as erro:
            logger.exception("Automação de volume falhou (%s)", intent.intent)
            return str(erro)
        except (KeyError, TypeError, ValueError) as erro:
            logger.exception("Parâmetros inválidos para automação de volume")
            return "Não consegui aplicar esse valor de volume. Use um valor entre 0 e 100."
        except Exception as erro:
            logger.exception("Falha inesperada na automação de volume")
            return "O controle de volume falhou; consulte o log técnico."

    if intent.category != "application":
        return None

    app = intent.application
    try:
        if intent.intent == "open_app":
            return app_manager.abrir_aplicativo(app)
        if intent.intent == "close_window":
            return app_manager.fechar_janela(app, todas=bool(intent.entities.get("all_windows")))
        if intent.intent == "close_browser_windows":
            return app_manager.fechar_todas_janelas_navegadores()
        if intent.intent == "close_current_window":
            return app_manager.fechar_janela_atual()
        if intent.intent == "terminate_app":
            if perfil == "publico":
                return "Encerrar processos está disponível somente no perfil privado."
            return app_manager.encerrar_aplicativo(app)
        if intent.intent == "minimize_app":
            return app_manager.minimizar_aplicativo(app)
        if intent.intent == "maximize_app":
            return app_manager.maximizar_aplicativo(app)
        if intent.intent == "focus_app":
            return app_manager.trazer_para_frente(app)
        return "Não reconheci essa operação de aplicativo."
    except Exception:
        logger.exception("Automação de aplicativo falhou: %s (%s)", app, intent.intent)
        return "A automação do aplicativo falhou; consulte o log técnico."


def executar_comando_local(texto: str | Intent, *, perfil="privado"):
    """Interpreta e despacha automações determinísticas sem chamar a IA."""
    intent = texto if isinstance(texto, Intent) else interpret(texto)
    return executar_intencao_local(intent, perfil=perfil)
