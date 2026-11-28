"""Memórias permanentes explícitas, separadas do histórico de conversas."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
import uuid
import unicodedata


DEFAULT_MEMORY_PATH = Path(__file__).resolve().parents[1] / "memoria" / "memorias_estruturadas.json"


def _now():
    return datetime.now(timezone.utc).isoformat()


class MemoryStore:
    def __init__(self, path=DEFAULT_MEMORY_PATH):
        self.path = Path(path)
        self.backup_path = self.path.with_suffix(self.path.suffix + ".bak")
        self._lock = threading.RLock()

    def remember(self, content: str, *, kind="information", project=None, source_conversation_id=None, authorized=False, tags=None):
        if authorized is not True:
            raise PermissionError("Salvar memória exige autorização explícita")
        if not content or not content.strip():
            raise ValueError("Memória não pode ser vazia")
        with self._lock:
            data = self._load()
            normalized = self._normalize(content)
            for existing in data["memories"]:
                if self._normalize(existing["content"]) == normalized and existing.get("kind") == kind and existing.get("project") == project:
                    return dict(existing)
            item = {
                "memory_id": str(uuid.uuid4()), "content": content.strip(), "kind": kind,
                "project": project, "source_conversation_id": source_conversation_id,
                "tags": list(tags or []), "created_at": _now(), "updated_at": _now(),
            }
            data["memories"].append(item)
            self._save(data)
            return dict(item)

    def update(self, memory_id: str, content: str, *, authorized=False, kind=None, project=None, tags=None):
        if authorized is not True:
            raise PermissionError("Atualizar memória exige autorização explícita")
        if not content or not content.strip():
            raise ValueError("Memória não pode ser vazia")
        with self._lock:
            data = self._load()
            for item in data["memories"]:
                if item["memory_id"] == memory_id:
                    item["content"] = content.strip()
                    if kind is not None:
                        item["kind"] = kind
                    if project is not None:
                        item["project"] = project
                    if tags is not None:
                        item["tags"] = list(tags)
                    item["updated_at"] = _now()
                    self._save(data)
                    return dict(item)
        raise KeyError(memory_id)

    def list(self, *, kind=None, project=None):
        values = self._load()["memories"]
        return [item for item in values if (kind is None or item["kind"] == kind) and (project is None or item.get("project") == project)]

    def search(self, query: str, *, limit=5):
        words = {word.casefold() for word in query.split() if len(word) >= 3}
        scored = []
        for item in self._load()["memories"]:
            haystack = f"{item['content']} {item.get('project') or ''} {' '.join(item.get('tags', []))}".casefold()
            score = sum(word in haystack for word in words)
            if score:
                scored.append((score, item))
        scored.sort(key=lambda pair: (pair[0], pair[1]["updated_at"]), reverse=True)
        return [dict(item) for _, item in scored[:limit]]

    def forget(self, memory_id: str) -> bool:
        with self._lock:
            data = self._load()
            kept = [item for item in data["memories"] if item["memory_id"] != memory_id]
            if len(kept) == len(data["memories"]):
                return False
            data["memories"] = kept
            self._save(data)
            return True

    def _load(self):
        if not self.path.exists():
            return {"version": 1, "memories": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("memories"), list):
                raise ValueError("Formato inválido")
            return data
        except (OSError, ValueError, json.JSONDecodeError):
            if self.backup_path.exists():
                return json.loads(self.backup_path.read_text(encoding="utf-8"))
            raise

    def _save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            import shutil
            shutil.copy2(self.path, self.backup_path)
        descriptor, temporary = tempfile.mkstemp(prefix="memory-", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                json.dump(data, output, ensure_ascii=False, indent=2)
                output.flush(); os.fsync(output.fileno())
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @staticmethod
    def _normalize(value: str) -> str:
        decomposed = unicodedata.normalize("NFKD", value.casefold())
        return " ".join("".join(c for c in decomposed if not unicodedata.combining(c)).split())

