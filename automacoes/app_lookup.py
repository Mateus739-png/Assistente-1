"""Busca segura de aplicativos no índice persistente.

Este módulo somente resolve registros existentes. Ele nunca executa arquivos,
não altera o índice e não interpreta texto como comando do sistema.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import unicodedata
from typing import Iterable

from .indice_store import DEFAULT_INDEX_PATH, IndexStore


def normalize_name(value: str) -> str:
    value = unicodedata.normalize("NFKD", str(value).casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    return re.sub(r"\s+", " ", value.replace("_", " ").replace("-", " ")).strip()


def expand_windows_path(value: str | os.PathLike[str]) -> Path:
    """Expande variáveis Windows e normaliza sem exigir que o caminho exista."""

    text = os.path.expandvars(os.fspath(value)).strip().strip("\"'")
    return Path(text).expanduser()


def resolve_shortcut(path: str | os.PathLike[str]) -> Path | None:
    """Resolve .lnk quando o suporte COM está disponível.

    A resolução é somente leitura. Em ambientes sem pywin32 o registro é
    considerado não resolvido e nunca é executado por engano.
    """

    shortcut = expand_windows_path(path)
    if shortcut.suffix.casefold() != ".lnk" or not shortcut.is_file():
        return shortcut if shortcut.is_file() else None
    try:
        import win32com.client  # type: ignore

        shell = win32com.client.Dispatch("WScript.Shell")
        target = shell.CreateShortCut(str(shortcut)).Targetpath
        if not target:
            return None
        resolved = expand_windows_path(target)
        return resolved if resolved.is_file() else None
    except Exception:
        return None


@dataclass(frozen=True)
class ApplicationCandidate:
    name: str
    path: Path
    source: str = "index"
    score: float = 0.0
    shortcut: Path | None = None


def _candidate_names(record: dict) -> Iterable[str]:
    yield str(record.get("name", ""))
    yield str(record.get("original_name", ""))
    path = str(record.get("path", ""))
    if path:
        yield Path(path).name
        yield Path(path).stem
    for alias in record.get("aliases", []) or []:
        yield str(alias)


def search_indexed_applications(
    query: str,
    *,
    store: IndexStore | None = None,
    limit: int = 8,
) -> list[ApplicationCandidate]:
    """Retorna candidatos existentes, ordenados por relevância.

    Registros ausentes, inválidos ou que não são executáveis/atalhos são
    descartados. O índice continua sendo apenas uma fonte de localização.
    """

    normalized_query = normalize_name(query)
    if not normalized_query:
        return []
    query_path = expand_windows_path(query)
    try:
        database = (store or IndexStore(DEFAULT_INDEX_PATH)).load()
    except (OSError, ValueError, TypeError):
        # A falha no índice não pode impedir aliases e lançadores conhecidos.
        return []
    results: list[ApplicationCandidate] = []
    seen: set[str] = set()
    for record in database.get("applications", []):
        if not isinstance(record, dict) or record.get("exists") is False:
            continue
        if record.get("validated_path") is False:
            continue
        raw_path = record.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        source_path = expand_windows_path(raw_path)
        target = resolve_shortcut(source_path)
        if target is None:
            continue
        # Nunca aceitar um destino não executável como aplicativo indexado.
        if target.suffix.casefold() not in {".exe", ".com", ".bat", ".cmd"}:
            continue
        key = os.path.normcase(str(target.resolve()))
        if key in seen:
            continue
        scores: list[float] = []
        for name in _candidate_names(record):
            candidate = normalize_name(name)
            if not candidate:
                continue
            if normalized_query == candidate or normalized_query == Path(candidate).stem:
                scores.append(1.0)
            elif candidate.startswith(normalized_query) or Path(candidate).stem.startswith(normalized_query):
                scores.append(0.86)
            elif normalized_query in candidate:
                scores.append(0.70)
        if query_path.is_absolute() and os.path.normcase(str(source_path)) == os.path.normcase(str(query_path)):
            scores.append(1.05)
        if not scores:
            continue
        seen.add(key)
        results.append(ApplicationCandidate(
            name=str(record.get("name") or target.stem),
            path=target.resolve(),
            score=max(scores),
            shortcut=source_path if source_path.suffix.casefold() == ".lnk" else None,
        ))
    results.sort(key=lambda item: (-item.score, len(str(item.path)), str(item.path).casefold()))
    return results[:limit]
