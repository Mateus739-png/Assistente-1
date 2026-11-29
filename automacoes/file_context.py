"""Contexto temporario dos resultados de uma pesquisa de arquivos."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
import threading
import time
from typing import Iterable

from .file_search import FileSearchResult
from .file_search import normalize_query


@dataclass(frozen=True)
class FileSearchSession:
    query: str
    results: tuple[FileSearchResult, ...]
    created_at: str
    origin: str = "text"
    expires_at: float = 0.0
    scope: str | None = None
    extension: str | None = None
    record_type: str | None = None
    drive: str | None = None
    removable_only: bool = False


class FileSearchContext:
    """Mantem a ultima pesquisa durante um periodo curto e controlado."""

    def __init__(self, *, ttl_seconds: float = 900.0, clock=time.monotonic):
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._lock = threading.RLock()
        self.session: FileSearchSession | None = None

    def remember(
        self,
        query: str,
        results: Iterable[FileSearchResult],
        *,
        origin: str = "text",
        scope: str | None = None,
        extension: str | None = None,
        record_type: str | None = None,
        drive: str | None = None,
        removable_only: bool = False,
    ) -> FileSearchSession:
        with self._lock:
            now = self._clock()
            session = FileSearchSession(
                query=query,
                results=tuple(results),
                created_at=datetime.now(timezone.utc).isoformat(),
                origin=origin,
                expires_at=now + self.ttl_seconds,
                scope=scope,
                extension=extension,
                record_type=record_type,
                drive=drive,
                removable_only=removable_only,
            )
            self.session = session
            return session

    def expire_if_stale(self) -> bool:
        with self._lock:
            if self.session is not None and self._clock() >= self.session.expires_at:
                self.session = None
                return True
            return False

    def clear(self) -> None:
        with self._lock:
            self.session = None

    def results_for_query(
        self,
        query: str,
        *,
        scope: str | None = None,
        extension: str | None = None,
        record_type: str | None = None,
        drive: str | None = None,
        removable_only: bool | None = None,
    ) -> tuple[FileSearchResult, ...] | None:
        """Retorna apenas os resultados da pesquisa ainda ativa e equivalente."""
        with self._lock:
            self.expire_if_stale()
            if self.session is None:
                return None
            if normalize_query(self.session.query) != normalize_query(query):
                return None
            filters = {
                "scope": scope,
                "extension": extension,
                "record_type": record_type,
                "drive": drive,
                "removable_only": removable_only,
            }
            for name, expected in filters.items():
                if expected is None:
                    continue
                actual = getattr(self.session, name)
                if actual is None and name in {"extension", "record_type"}:
                    attribute = "record_type" if name == "record_type" else "extension"
                    if any(getattr(result, attribute, None) != expected for result in self.session.results):
                        return None
                    continue
                if name in {"extension", "drive"}:
                    actual = (actual or "").casefold()
                    expected = (expected or "").casefold()
                if actual != expected:
                    return None
            return self.session.results

    def select(self, reference: str) -> FileSearchResult | None:
        """Seleciona uma posicao ou unidade apenas quando a referencia e clara."""
        with self._lock:
            self.expire_if_stale()
            if self.session is None:
                return None
            value = re.sub(r"\s+", " ", reference.casefold().strip())
            value = re.sub(r"\s+(?:resultado|result)$", "", value).strip()
            positions = {"primeiro": 0, "primeira": 0, "first": 0, "segundo": 1, "segunda": 1, "second": 1, "terceiro": 2, "terceira": 2, "third": 2}
            if value in {"ultimo", "último", "last", "última", "ultima"}:
                return self.session.results[-1] if self.session.results else None
            if value in positions:
                index = positions[value]
                return self.session.results[index] if index < len(self.session.results) else None
            unit = re.search(r"\b(?:unidade|drive|disco)\s*([a-z])\s*:\s*", value) or re.search(r"\b([a-z])\s*:\s*", value)
            if unit:
                matches = [item for item in self.session.results if item.drive.casefold() == f"{unit.group(1)}:"]
                return matches[0] if len(matches) == 1 else None
            if "pendrive" in value or "usb" in value:
                matches = [item for item in self.session.results if item.drive and item.drive.casefold() != "c:"]
                return matches[0] if len(matches) == 1 else None
            return None
