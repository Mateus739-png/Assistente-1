"""Armazenamento persistente e seguro do índice local do Jarvis.

Este módulo define apenas o formato e a persistência do índice. Ele não faz
varredura, não abre arquivos e não depende da interface.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
from typing import Any, Iterable, Mapping
from uuid import NAMESPACE_URL, uuid5


DEFAULT_INDEX_PATH = Path(__file__).resolve().parents[1] / "memoria" / "indice_arquivos.json"
SCHEMA_VERSION = 1


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalise_path(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def record_id_for(path: str | os.PathLike[str], record_type: str = "file") -> str:
    """Retorna um identificador estável para um caminho e seu tipo."""

    value = f"{record_type.casefold()}:{_normalise_path(path)}"
    return str(uuid5(NAMESPACE_URL, value))


@dataclass
class IndexRecord:
    """Registro serializável de um item encontrado no computador."""

    name: str
    path: str
    record_type: str = "file"
    original_name: str | None = None
    extension: str = ""
    category: str = "other"
    size: int | None = None
    modified_at: str | None = None
    last_checked_at: str | None = None
    exists: bool = True
    validated_path: bool = False
    aliases: list[str] = field(default_factory=list)
    record_id: str = ""

    def __post_init__(self) -> None:
        self.path = os.path.abspath(os.fspath(self.path))
        self.record_type = self.record_type.casefold()
        self.record_id = self.record_id or record_id_for(self.path, self.record_type)
        if self.original_name is None:
            self.original_name = self.name
        self.aliases = list(dict.fromkeys(str(alias) for alias in self.aliases if str(alias).strip()))

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["type"] = data.pop("record_type")
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "IndexRecord":
        if not isinstance(data, Mapping):
            raise ValueError("Registro do índice precisa ser um objeto JSON")
        path = data.get("path")
        name = data.get("name") or (Path(path).name if path else None)
        if not isinstance(path, str) or not path.strip() or not isinstance(name, str):
            raise ValueError("Registro do índice precisa de name e path")
        known = {
            "name", "path", "record_type", "type", "original_name", "extension",
            "category", "size", "modified_at", "last_checked_at", "exists",
            "validated_path", "aliases", "record_id",
        }
        values = {key: data[key] for key in known if key in data}
        values["record_type"] = values.pop("record_type", values.pop("type", "file"))
        values["name"] = name
        values["path"] = path
        if not isinstance(values.get("aliases", []), list):
            values["aliases"] = []
        return cls(**values)


def empty_database() -> dict[str, Any]:
    return {
        "version": SCHEMA_VERSION,
        "last_scan": None,
        "roots": [],
        "drives": [],
        "applications": [],
        "files": [],
        "folders": [],
        "errors": [],
    }


class IndexStore:
    """Persistência thread-safe do índice, com backup e recuperação."""

    def __init__(self, path: str | os.PathLike[str] = DEFAULT_INDEX_PATH):
        self.path = Path(path)
        self.backup_path = self.path.with_suffix(self.path.suffix + ".bak")
        self._lock = threading.RLock()

    def load(self, *, recover: bool = True) -> dict[str, Any]:
        with self._lock:
            if not self.path.exists():
                if recover and self.backup_path.exists():
                    return self.recover()
                return empty_database()
            try:
                return self._normalise_database(self._read_json(self.path))
            except (OSError, ValueError, json.JSONDecodeError):
                if not recover or not self.backup_path.exists():
                    raise
                return self.recover()

    def save(self, database: Mapping[str, Any]) -> dict[str, Any]:
        """Salva o banco com backup anterior e substituição atômica."""

        with self._lock:
            normalised = self._normalise_database(database)
            normalised["version"] = SCHEMA_VERSION
            if normalised.get("last_scan") is None:
                normalised["last_scan"] = _utc_now()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists():
                shutil.copy2(self.path, self.backup_path)
            self._atomic_write(normalised)
            return normalised

    def backup(self) -> Path:
        with self._lock:
            if not self.path.exists():
                raise FileNotFoundError(self.path)
            self.backup_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.path, self.backup_path)
            return self.backup_path

    def recover(self) -> dict[str, Any]:
        with self._lock:
            if not self.backup_path.exists():
                raise FileNotFoundError(self.backup_path)
            recovered = self._normalise_database(self._read_json(self.backup_path))
            self._atomic_write(recovered)
            return recovered

    def upsert(self, record: IndexRecord) -> dict[str, Any]:
        with self._lock:
            database = self.load()
            bucket = self._bucket(record.record_type)
            records = [item for item in database[bucket] if item.get("record_id") != record.record_id]
            records.append(record.to_dict())
            database[bucket] = records
            return self.save(database)

    def remove(self, record_id: str) -> bool:
        with self._lock:
            database = self.load()
            removed = False
            for bucket in ("applications", "files", "folders"):
                kept = [item for item in database[bucket] if item.get("record_id") != record_id]
                removed = removed or len(kept) != len(database[bucket])
                database[bucket] = kept
            if removed:
                self.save(database)
            return removed

    def update_drives(self, drives: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
        """Atualiza somente o inventário de unidades, preservando arquivos."""
        with self._lock:
            database = self.load()
            unique = {}
            for drive in drives:
                if not isinstance(drive, Mapping):
                    continue
                letter = str(drive.get("letter", "")).upper().rstrip("\\")
                if letter:
                    item = dict(drive)
                    item["letter"] = letter
                    unique[letter] = item
            database["drives"] = list(unique.values())
            return self.save(database)

    def merge_roots(self, roots: Iterable[str | os.PathLike[str]]) -> dict[str, Any]:
        """Adiciona raízes sem duplicação e sem remover raízes antigas."""
        with self._lock:
            database = self.load()
            existing = {os.path.normcase(os.path.abspath(str(root))): str(root) for root in database.get("roots", [])}
            for root in roots:
                value = os.path.abspath(os.fspath(root))
                existing.setdefault(os.path.normcase(value), value)
            database["roots"] = list(existing.values())
            return self.save(database)

    @staticmethod
    def _bucket(record_type: str) -> str:
        return {"application": "applications", "folder": "folders", "file": "files"}.get(record_type, "files")

    @staticmethod
    def _normalise_database(data: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(data, Mapping):
            raise ValueError("Índice precisa ser um objeto JSON")
        result = empty_database()
        result["version"] = int(data.get("version", SCHEMA_VERSION))
        result["last_scan"] = data.get("last_scan")
        result["roots"] = [str(root) for root in data.get("roots", []) if str(root).strip()]
        raw_drives = data.get("drives", [])
        result["drives"] = [dict(drive) for drive in raw_drives if isinstance(drive, Mapping)] if isinstance(raw_drives, list) else []
        result["errors"] = list(data.get("errors", [])) if isinstance(data.get("errors", []), list) else []
        for bucket in ("applications", "files", "folders"):
            raw_records = data.get(bucket, [])
            if not isinstance(raw_records, list):
                raise ValueError(f"Campo {bucket} precisa ser uma lista")
            records = []
            seen = set()
            for raw in raw_records:
                record = IndexRecord.from_dict(raw)
                if record.record_id in seen:
                    continue
                seen.add(record.record_id)
                records.append(record.to_dict())
            result[bucket] = records
        return result

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        with path.open("r", encoding="utf-8") as source:
            data = json.load(source)
        if not isinstance(data, dict):
            raise ValueError("Índice precisa conter um objeto JSON")
        return data

    def _atomic_write(self, data: Mapping[str, Any]) -> None:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f"{self.path.stem}-", suffix=".tmp", dir=self.path.parent
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                json.dump(data, output, ensure_ascii=False, indent=2)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary_name, self.path)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)


def make_record(**kwargs: Any) -> IndexRecord:
    """Atalho para criar registros a partir do futuro indexador."""

    return IndexRecord(**kwargs)

