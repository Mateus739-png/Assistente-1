"""Motor determinístico de pesquisa sobre o índice persistente."""

from __future__ import annotations

from dataclasses import dataclass
import difflib
import os
from pathlib import Path
import re
import unicodedata
from typing import Any, Iterable

from .indice_store import DEFAULT_INDEX_PATH, IndexStore
from . import unidades


def normalize_query(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value).casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"\s+", " ", text.replace("_", " ").replace("-", " ")).strip()


def normalize_extension(extension: str | None) -> str | None:
    if not extension:
        return None
    value = normalize_query(extension).strip()
    if not value:
        return None
    return value if value.startswith(".") else f".{value}"


@dataclass(frozen=True)
class FileSearchResult:
    record_id: str
    name: str
    path: Path
    record_type: str
    category: str
    extension: str
    score: float
    matched_by: str
    exists: bool = True
    drive: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "name": self.name,
            "path": str(self.path),
            "type": self.record_type,
            "category": self.category,
            "extension": self.extension,
            "score": round(self.score, 4),
            "matched_by": self.matched_by,
            "exists": self.exists,
            "drive": self.drive,
        }


def _drive_for(path: Path) -> str:
    return (path.drive or (path.anchor[:2] if len(path.anchor) >= 2 else path.anchor)).upper()


def _similarity(query: str, candidate: str) -> float:
    if not query or not candidate:
        return 0.0
    if query == candidate:
        return 1.0
    if query in candidate:
        return 0.78 + min(0.12, len(query) / max(len(candidate), 1) * 0.12)
    return difflib.SequenceMatcher(None, query, candidate).ratio()


class FileSearchEngine:
    """Consulta registros sem acessar conteúdo ou iniciar arquivos."""

    def __init__(self, store: IndexStore | None = None):
        self.store = store or IndexStore(DEFAULT_INDEX_PATH)

    def search(
        self,
        query: str | None = None,
        *,
        extension: str | None = None,
        record_type: str | None = None,
        category: str | None = None,
        drive: str | None = None,
        root: str | os.PathLike[str] | None = None,
        limit: int = 20,
        fuzzy: bool = True,
        include_unavailable: bool = False,
        removable_only: bool = False,
    ) -> list[FileSearchResult]:
        query_normalized = normalize_query(query or "")
        extension_normalized = normalize_extension(extension)
        type_normalized = normalize_query(record_type or "")
        category_normalized = normalize_query(category or "")
        drive_normalized = str(drive or "").upper().rstrip("\\/")
        removable_drives = None
        if removable_only:
            removable_drives = {
                item.letter.upper().rstrip("\\/")
                for item in unidades.detect_drives()
                if item.removable and item.available
            }
            if drive_normalized:
                removable_drives.intersection_update({drive_normalized})
            if not removable_drives:
                return []
        root_path = Path(root).expanduser().resolve() if root else None
        if limit <= 0:
            return []

        try:
            database = self.store.load()
        except (OSError, ValueError, TypeError):
            return []

        buckets: Iterable[tuple[str, str]] = (
            ("applications", "application"),
            ("files", "file"),
            ("folders", "folder"),
        )
        results: list[FileSearchResult] = []
        for bucket, default_type in buckets:
            for record in database.get(bucket, []):
                result = self._match(
                    record,
                    default_type=default_type,
                    query=query_normalized,
                    extension=extension_normalized,
                    record_type=type_normalized,
                    category=category_normalized,
                    drive=drive_normalized,
                    root=root_path,
                    fuzzy=fuzzy,
                    include_unavailable=include_unavailable,
                    removable_drives=removable_drives,
                )
                if result is not None:
                    results.append(result)
        results.sort(key=lambda item: (-item.score, len(str(item.path)), str(item.path).casefold()))
        return results[:limit]

    @staticmethod
    def _match(record, *, default_type, query, extension, record_type, category,
               drive, root, fuzzy, include_unavailable, removable_drives=None):
        if not isinstance(record, dict):
            return None
        raw_path = record.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            return None
        path = Path(os.path.expandvars(raw_path)).expanduser()
        exists = bool(record.get("exists", True)) and path.exists()
        if not exists and not include_unavailable:
            return None
        actual_type = normalize_query(record.get("type", record.get("record_type", default_type))) or default_type
        actual_category = normalize_query(record.get("category", "other"))
        actual_extension = normalize_extension(record.get("extension") or path.suffix) or ""
        actual_drive = _drive_for(path)
        if removable_drives is not None and actual_drive not in removable_drives:
            return None
        if record_type and actual_type != record_type:
            return None
        if category and actual_category != category:
            return None
        if extension and actual_extension != extension:
            return None
        if drive and actual_drive != drive:
            return None
        if root is not None:
            try:
                path.resolve().relative_to(root)
            except ValueError:
                return None

        names = [str(record.get("name", "")), str(record.get("original_name", "")), path.name, path.stem]
        names.extend(str(alias) for alias in record.get("aliases", []) or [])
        normalized_names = [normalize_query(name) for name in names if name.strip()]
        score = 0.0
        matched_by = "filter"
        if query:
            scores = [(_similarity(query, name), name) for name in normalized_names]
            score, best_name = max(scores, default=(0.0, ""))
            if score < (0.55 if fuzzy else 0.999):
                return None
            matched_by = "exact" if score >= 0.999 else ("partial" if query in best_name else "approximate")
            if best_name == normalize_query(path.stem) and path.suffix:
                matched_by = "stem" if matched_by == "exact" else matched_by
        if extension or record_type or category or drive or root is not None:
            score = max(score, 0.5)
        if extension and actual_extension == extension:
            score += 0.08
        if exists:
            score += 0.02
        return FileSearchResult(
            record_id=str(record.get("record_id", "")),
            name=str(record.get("name") or path.name),
            path=path,
            record_type=actual_type,
            category=actual_category,
            extension=actual_extension,
            score=score,
            matched_by=matched_by,
            exists=exists,
            drive=actual_drive,
        )


def search_files(query: str | None = None, **filters: Any) -> list[FileSearchResult]:
    """Atalho público para consultar o índice padrão."""
    return FileSearchEngine().search(query, **filters)
