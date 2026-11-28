"""Armazenamento persistente separado para preferências autorizadas.

Mensagens e tarefas não são gravadas por este módulo. A gravação exige
autorização explícita em cada chamada.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any


ARQUIVO_PREFERENCIAS = Path(__file__).resolve().parent.parent / "memoria" / "preferencias.json"


class PreferenceStore:
    def __init__(self, path: str | os.PathLike[str] = ARQUIVO_PREFERENCIAS):
        self.path = Path(path)
        self._lock = threading.RLock()

    def list(self) -> dict[str, Any]:
        with self._lock:
            data = self._read()
            return {key: item["value"] for key, item in data["preferences"].items()}

    def get(self, key: str, default: Any = None) -> Any:
        normalized = self._key(key)
        with self._lock:
            item = self._read()["preferences"].get(normalized)
            return item["value"] if item else default

    def save(self, key: str, value: Any, *, authorized: bool = False) -> None:
        if authorized is not True:
            raise PermissionError("Saving a preference requires explicit user authorization")
        normalized = self._key(key)
        if not isinstance(value, (str, int, float, bool, list, dict)):
            raise TypeError("Preference values must be JSON-compatible")
        with self._lock:
            data = self._read()
            data["preferences"][normalized] = {
                "value": value,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            self._write(data)

    def forget(self, key: str | None = None) -> bool:
        with self._lock:
            data = self._read()
            if key is None:
                existed = bool(data["preferences"])
                data["preferences"] = {}
            else:
                existed = data["preferences"].pop(self._key(key), None) is not None
            if existed:
                self._write(data)
            return existed

    @staticmethod
    def _key(key: str) -> str:
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Preference key cannot be empty")
        return " ".join(key.casefold().split())

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "preferences": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError("Preference storage is not valid JSON; refusing to overwrite it") from error
        except OSError:
            raise
        if not isinstance(data, dict) or not isinstance(data.get("preferences"), dict):
            raise ValueError("Preference storage has an unsupported structure")
        return {"version": 1, "preferences": data["preferences"]}

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temp_name = tempfile.mkstemp(prefix="preferences-", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                json.dump(data, output, ensure_ascii=False, indent=2)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temp_name, self.path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)


_DEFAULT_STORE = PreferenceStore()


def save_preference(key: str, value: Any, *, authorized: bool = False) -> None:
    _DEFAULT_STORE.save(key, value, authorized=authorized)


def get_preference(key: str, default: Any = None) -> Any:
    return _DEFAULT_STORE.get(key, default)


def list_preferences() -> dict[str, Any]:
    return _DEFAULT_STORE.list()


def forget_preference(key: str | None = None) -> bool:
    return _DEFAULT_STORE.forget(key)
