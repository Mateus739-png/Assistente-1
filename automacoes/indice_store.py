"""Armazenamento persistente e seguro do índice local do Jarvis.

Este módulo define apenas o formato e a persistência do índice. Ele não faz
varredura, não abre arquivos e não depende da interface.
"""

from __future__ import annotations

import ctypes
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
from typing import Any, Callable, Iterable, Mapping
from uuid import NAMESPACE_URL, UUID, uuid5


DEFAULT_INDEX_PATH = Path(__file__).resolve().parents[1] / "memoria" / "indice_arquivos.json"
SCHEMA_VERSION = 1
LEGACY_SCHEMA_VERSIONS = frozenset({0})


class IndexStoreValidationError(ValueError):
    """Dados do indice com tipo ou estrutura incompativel."""


class IndexRecordValidationError(IndexStoreValidationError):
    """Registro individual invalido; o banco inteiro permanece intacto."""


class ConflictingIndexRecordError(IndexStoreValidationError):
    """Mesmo record_id associado a identidades de registro incompatíveis."""


class InvalidIndexVersionError(IndexStoreValidationError):
    """Versao ausente de suporte ou com formato invalido."""


class UnsupportedIndexVersionError(IndexStoreValidationError):
    """O indice foi criado por uma versao futura do esquema."""


class IndexStoreRecoveryError(IndexStoreValidationError):
    """Principal e backup nao permitem uma operacao segura de recuperacao."""


class IndexStoreBusyError(RuntimeError):
    """O indice permaneceu bloqueado ate o timeout configurado."""


class IndexStoreLockError(RuntimeError):
    """Falha ao abrir, adquirir ou liberar o lock do indice."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _absolute_path(path: str | os.PathLike[str]) -> str:
    try:
        raw = os.fspath(path)
    except (TypeError, ValueError) as error:
        raise IndexRecordValidationError("path precisa ser uma string ou PathLike valido") from error
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise IndexRecordValidationError("path precisa ser uma string nao vazia")
    try:
        return os.path.abspath(raw)
    except (OSError, TypeError, ValueError) as error:
        raise IndexRecordValidationError("path nao pode ser normalizado") from error


def _normalise_path(path: str | os.PathLike[str]) -> str:
    """Chave canonica de caminho, sem resolver links simbolicos."""
    return os.path.normcase(_absolute_path(path))


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", ctypes.c_uint32),
        ("OffsetHigh", ctypes.c_uint32),
        ("hEvent", ctypes.c_void_p),
    ]


class _SharedPathLockState:
    def __init__(self):
        self.thread_lock = threading.RLock()
        self.local = threading.local()


_PATH_LOCK_STATES: dict[str, _SharedPathLockState] = {}
_PATH_LOCK_STATES_GUARD = threading.Lock()


def _validate_lock_timeout(timeout: float) -> float:
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise TypeError("lock_timeout precisa ser um numero finito nao negativo")
    value = float(timeout)
    if not math.isfinite(value) or value < 0 or value > threading.TIMEOUT_MAX:
        raise ValueError("lock_timeout precisa ser um numero finito nao negativo")
    return value


class _WindowsByteRangeLock:
    """Lock de uma regiao fixa usando LockFileEx/UnlockFileEx."""

    LOCKFILE_FAIL_IMMEDIATELY = 0x00000001
    LOCKFILE_EXCLUSIVE_LOCK = 0x00000002
    ERROR_LOCK_VIOLATION = 33
    GENERIC_READ_WRITE = 0xC0000000
    FILE_SHARE_READ_WRITE = 0x00000003
    OPEN_ALWAYS = 4
    FILE_ATTRIBUTE_NORMAL = 0x00000080

    def __init__(self, path: Path, index_path: Path):
        self.path = path
        self.index_path = index_path
        self._handle = None
        self._overlapped = None
        self._locked = False
        self._kernel32 = None

    @staticmethod
    def _api():
        try:
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateFileW.argtypes = [
                wintypes.LPCWSTR,
                wintypes.DWORD,
                wintypes.DWORD,
                ctypes.c_void_p,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.HANDLE,
            ]
            kernel32.CreateFileW.restype = ctypes.c_void_p
            kernel32.LockFileEx.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.DWORD,
                ctypes.POINTER(_OVERLAPPED),
            ]
            kernel32.LockFileEx.restype = wintypes.BOOL
            kernel32.UnlockFileEx.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.DWORD,
                ctypes.POINTER(_OVERLAPPED),
            ]
            kernel32.UnlockFileEx.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            return kernel32
        except (AttributeError, OSError) as error:
            raise IndexStoreLockError("Nao foi possivel inicializar a API LockFileEx do Windows") from error

    def _ensure_lock_file(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a+b") as lock_file:
                lock_file.seek(0, os.SEEK_END)
                if lock_file.tell() == 0:
                    lock_file.write(b"\0")
                    lock_file.flush()
        except OSError as error:
            raise IndexStoreLockError(
                f"Nao foi possivel abrir o arquivo de lock do indice: {self.path}"
            ) from error

    def _close_handle(self) -> None:
        if self._handle is None:
            return
        handle, self._handle = self._handle, None
        if not self._kernel32.CloseHandle(handle):
            error_code = ctypes.get_last_error()
            raise IndexStoreLockError(
                f"Falha ao fechar o handle do lock do indice (WinError {error_code})"
            )

    def acquire(self, timeout: float) -> None:
        self._ensure_lock_file()
        self._kernel32 = self._api()
        invalid_handle = ctypes.c_void_p(-1).value
        self._handle = self._kernel32.CreateFileW(
            str(self.path),
            self.GENERIC_READ_WRITE,
            self.FILE_SHARE_READ_WRITE,
            None,
            self.OPEN_ALWAYS,
            self.FILE_ATTRIBUTE_NORMAL,
            None,
        )
        if self._handle is None or self._handle == invalid_handle:
            error_code = ctypes.get_last_error()
            self._handle = None
            raise IndexStoreLockError(
                f"Nao foi possivel abrir o arquivo de lock do indice (WinError {error_code})"
            )

        deadline = time.monotonic() + timeout
        flags = self.LOCKFILE_EXCLUSIVE_LOCK | self.LOCKFILE_FAIL_IMMEDIATELY
        while True:
            overlapped = _OVERLAPPED()
            if self._kernel32.LockFileEx(self._handle, flags, 0, 1, 0, ctypes.byref(overlapped)):
                self._overlapped = overlapped
                self._locked = True
                return

            error_code = ctypes.get_last_error()
            if error_code != self.ERROR_LOCK_VIOLATION:
                try:
                    self._close_handle()
                finally:
                    raise IndexStoreLockError(
                        f"Falha ao adquirir o lock do indice (WinError {error_code})"
                    ) from ctypes.WinError(error_code)

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._close_handle()
                raise IndexStoreBusyError(
                    f"Indice ocupado: timeout aguardando o bloqueio de {self.index_path}"
                )
            time.sleep(min(0.05, remaining))

    def release(self) -> None:
        error = None
        try:
            if self._locked:
                if not self._kernel32.UnlockFileEx(self._handle, 0, 1, 0, ctypes.byref(self._overlapped)):
                    error_code = ctypes.get_last_error()
                    error = IndexStoreLockError(
                        f"Falha ao liberar o lock do indice (WinError {error_code})"
                    )
                    error.__cause__ = ctypes.WinError(error_code)
        finally:
            self._locked = False
            self._overlapped = None
            try:
                self._close_handle()
            except Exception as close_error:
                if error is None:
                    error = close_error
        if error is not None:
            raise error


class _PosixByteRangeLock:
    """Fallback POSIX com flock nao bloqueante e timeout controlado."""

    def __init__(self, path: Path, index_path: Path):
        self.path = path
        self.index_path = index_path
        self._file = None
        self._fcntl = None

    def acquire(self, timeout: float) -> None:
        import errno
        import fcntl

        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._file = self.path.open("a+b")
        except OSError as error:
            raise IndexStoreLockError(f"Nao foi possivel abrir o arquivo de lock: {self.path}") from error
        self._fcntl = fcntl
        deadline = time.monotonic() + timeout
        while True:
            try:
                self._fcntl.flock(self._file.fileno(), self._fcntl.LOCK_EX | self._fcntl.LOCK_NB)
                return
            except OSError as error:
                if error.errno not in {errno.EACCES, errno.EAGAIN}:
                    self._file.close()
                    self._file = None
                    raise IndexStoreLockError(f"Falha ao adquirir o lock do indice: {self.path}") from error
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._file.close()
                    self._file = None
                    raise IndexStoreBusyError(
                        f"Indice ocupado: timeout aguardando o bloqueio de {self.index_path}"
                    ) from error
                time.sleep(min(0.05, remaining))

    def release(self) -> None:
        if self._file is None:
            return
        file_obj, self._file = self._file, None
        try:
            self._fcntl.flock(file_obj.fileno(), self._fcntl.LOCK_UN)
        finally:
            file_obj.close()


def _process_lock(path: Path, index_path: Path):
    if os.name == "nt":
        return _WindowsByteRangeLock(path, index_path)
    return _PosixByteRangeLock(path, index_path)


class _IndexPathLock:
    def __init__(self, key: str, lock_path: Path, index_path: Path, timeout: float):
        with _PATH_LOCK_STATES_GUARD:
            state = _PATH_LOCK_STATES.get(key)
            if state is None:
                state = _SharedPathLockState()
                _PATH_LOCK_STATES[key] = state
        self._state = state
        self._lock_path = lock_path
        self._index_path = index_path
        self._timeout = timeout

    def __enter__(self):
        started = time.monotonic()
        remaining = max(0.0, self._timeout - (time.monotonic() - started))
        if not self._state.thread_lock.acquire(timeout=remaining):
            raise IndexStoreBusyError(
                f"Indice ocupado: timeout aguardando o bloqueio de {self._index_path}"
            )

        stack = getattr(self._state.local, "stack", None)
        if stack is None:
            stack = []
            self._state.local.stack = stack
        process_lock = None
        acquired_process_lock = False
        try:
            if not stack:
                process_lock = _process_lock(self._lock_path, self._index_path)
                remaining = max(0.0, self._timeout - (time.monotonic() - started))
                process_lock.acquire(remaining)
                acquired_process_lock = True
            stack.append(process_lock)
        except Exception:
            try:
                if acquired_process_lock:
                    process_lock.release()
            finally:
                self._state.thread_lock.release()
            raise
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        stack = self._state.local.stack
        process_lock = stack.pop()
        release_error = None
        try:
            if process_lock is not None:
                process_lock.release()
        except Exception as error:
            release_error = error
        finally:
            self._state.thread_lock.release()
        if release_error is not None and exc_type is None:
            raise release_error
        return False


def record_id_for(path: str | os.PathLike[str], record_type: str = "file") -> str:
    """Retorna um identificador estável para um caminho e seu tipo."""

    if not isinstance(record_type, str) or record_type.strip().casefold() not in {"file", "folder", "application"}:
        raise IndexRecordValidationError("record_type precisa ser file, folder ou application")
    value = f"{record_type.strip().casefold()}:{_normalise_path(path)}"
    return str(uuid5(NAMESPACE_URL, value))


@dataclass
class IndexRecord:
    """Registro validado e serializavel de um item indexado."""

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
        if not isinstance(self.name, str) or not self.name.strip() or "\x00" in self.name:
            raise IndexRecordValidationError("name precisa ser uma string nao vazia")
        self.name = self.name.strip()
        self.path = _absolute_path(self.path)

        if not isinstance(self.record_type, str):
            raise IndexRecordValidationError("record_type precisa ser uma string")
        self.record_type = self.record_type.strip().casefold()
        if self.record_type not in {"file", "folder", "application"}:
            raise IndexRecordValidationError("record_type precisa ser file, folder ou application")

        if (
            not isinstance(self.extension, str)
            or "\x00" in self.extension
            or any(char in self.extension for char in "/\\")
            or (self.extension and not self.extension.strip())
        ):
            raise IndexRecordValidationError("extension precisa ser uma string valida")
        self.extension = self.extension.strip().casefold()
        if not isinstance(self.category, str) or not self.category.strip() or "\x00" in self.category:
            raise IndexRecordValidationError("category precisa ser uma string nao vazia")
        self.category = self.category.strip().casefold()

        if self.size is not None and (type(self.size) is not int or self.size < 0):
            raise IndexRecordValidationError("size precisa ser inteiro nao negativo ou None")
        for field_name in ("modified_at", "last_checked_at"):
            value = getattr(self, field_name)
            if value is not None and (not isinstance(value, str) or "\x00" in value):
                raise IndexRecordValidationError(f"{field_name} precisa ser string ou None")
        for field_name in ("exists", "validated_path"):
            if type(getattr(self, field_name)) is not bool:
                raise IndexRecordValidationError(f"{field_name} precisa ser booleano")

        if self.original_name is None:
            self.original_name = self.name
        elif not isinstance(self.original_name, str) or not self.original_name.strip() or "\x00" in self.original_name:
            raise IndexRecordValidationError("original_name precisa ser string nao vazia ou None")

        if not isinstance(self.aliases, list):
            raise IndexRecordValidationError("aliases precisa ser uma lista de strings")
        normalized_aliases = []
        for alias in self.aliases:
            if not isinstance(alias, str) or not alias.strip() or "\x00" in alias:
                raise IndexRecordValidationError("cada alias precisa ser uma string nao vazia")
            value = alias.strip()
            if value not in normalized_aliases:
                normalized_aliases.append(value)
        self.aliases = normalized_aliases

        if self.record_id in (None, ""):
            self.record_id = record_id_for(self.path, self.record_type)
        elif not isinstance(self.record_id, str) or self.record_id != self.record_id.strip():
            raise IndexRecordValidationError("record_id precisa ser um UUID valido ou estar ausente")
        else:
            try:
                UUID(self.record_id)
            except (ValueError, AttributeError) as error:
                raise IndexRecordValidationError("record_id precisa ser um UUID valido ou estar ausente") from error
            self.record_id = str(UUID(self.record_id))

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["type"] = data.pop("record_type")
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "IndexRecord":
        if not isinstance(data, Mapping):
            raise IndexRecordValidationError("Registro do indice precisa ser um objeto JSON")
        if any(not isinstance(key, str) for key in data):
            raise IndexRecordValidationError("Chaves do registro precisam ser strings")
        path = data.get("path")
        name = data.get("name")
        if not isinstance(path, str) or not path.strip() or not isinstance(name, str) or not name.strip():
            raise IndexRecordValidationError("Registro do indice precisa de name e path nao vazios")
        if "record_type" in data and "type" in data:
            primary_type, legacy_type = data["record_type"], data["type"]
            if (
                not isinstance(primary_type, str)
                or not isinstance(legacy_type, str)
                or primary_type.strip().casefold() != legacy_type.strip().casefold()
            ):
                raise IndexRecordValidationError("type e record_type nao podem divergir")

        known = {
            "name", "path", "record_type", "type", "original_name", "extension",
            "category", "size", "modified_at", "last_checked_at", "exists",
            "validated_path", "aliases", "record_id",
        }
        values = {key: data[key] for key in known if key in data and key != "type"}
        values["record_type"] = data.get("record_type", data.get("type", "file"))
        values["name"] = name
        values["path"] = path
        values.setdefault("original_name", None)
        values.setdefault("extension", "")
        values.setdefault("category", "other")
        values.setdefault("size", None)
        values.setdefault("modified_at", None)
        values.setdefault("last_checked_at", None)
        values.setdefault("exists", True)
        values.setdefault("validated_path", False)
        values.setdefault("aliases", [])
        values.setdefault("record_id", "")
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

    def __init__(
        self,
        path: str | os.PathLike[str] = DEFAULT_INDEX_PATH,
        *,
        lock_timeout: float = 10.0,
    ):
        self.path = Path(path)
        self.backup_path = self.path.with_suffix(self.path.suffix + ".bak")
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        self.lock_timeout = _validate_lock_timeout(lock_timeout)
        lock_key = _normalise_path(self.path)
        self._lock = _IndexPathLock(lock_key, self.lock_path, self.path, self.lock_timeout)

    def load(self, *, recover: bool = True) -> dict[str, Any]:
        with self._lock:
            try:
                self.path.stat()
            except FileNotFoundError:
                if not recover:
                    return empty_database()
                try:
                    self.backup_path.stat()
                except FileNotFoundError:
                    return empty_database()
                return self.recover()
            except OSError:
                # An unreadable primary may still be valid. Do not replace it
                # with an older backup merely because access failed.
                raise

            try:
                raw = self._read_json(self.path)
            except (json.JSONDecodeError, UnicodeDecodeError) as error:
                if not recover:
                    raise
                try:
                    self.backup_path.stat()
                except FileNotFoundError:
                    raise error
                return self.recover()
            return self._normalise_database(raw)

    def save(self, database: Mapping[str, Any]) -> dict[str, Any]:
        """Valida os dados e persiste-os sem substituir backups por dados ruins."""

        with self._lock:
            normalised = self._normalise_database(database)
            if normalised.get("last_scan") is None:
                normalised["last_scan"] = _utc_now()
            self.path.parent.mkdir(parents=True, exist_ok=True)

            try:
                current = self._read_validated_database(self.path)
            except FileNotFoundError:
                current = None
            except UnsupportedIndexVersionError:
                # Um formato futuro pode ser valido para uma versao mais nova.
                raise
            except (json.JSONDecodeError, UnicodeDecodeError, IndexStoreValidationError) as primary_error:
                # Nunca use um principal invalido como origem do backup.
                try:
                    self._read_validated_database(self.backup_path)
                except FileNotFoundError as error:
                    raise IndexStoreRecoveryError(
                        "Principal invalido e nenhum backup disponivel; arquivos preservados"
                    ) from primary_error
                except UnsupportedIndexVersionError:
                    raise
                except (json.JSONDecodeError, UnicodeDecodeError, IndexStoreValidationError) as backup_error:
                    raise IndexStoreRecoveryError(
                        "Principal e backup invalidos; nenhum arquivo foi sobrescrito"
                    ) from backup_error
                # O backup validado permanece intacto; o novo principal tambem
                # foi validado acima e sera instalado atomicamente.
                self._atomic_write(normalised)
                return normalised

            if current == normalised:
                try:
                    self._read_validated_database(self.backup_path)
                except FileNotFoundError:
                    pass
                except UnsupportedIndexVersionError:
                    # Sem alteracao no principal, preserve o backup desconhecido.
                    pass
                except (json.JSONDecodeError, UnicodeDecodeError, IndexStoreValidationError):
                    self._refresh_backup_from_primary(current)
                return current
            if current is not None:
                self._refresh_backup_from_primary(current)
            self._atomic_write(normalised)
            return normalised

    def transact(self, update: Callable[[dict[str, Any]], Mapping[str, Any]]) -> dict[str, Any]:
        """Aplica uma atualização ao banco mais recente sob o lock do índice.

        A função recebida deve fazer somente uma transformação em memória e
        retornar o banco atualizado. A leitura, a transformação e a gravação
        permanecem na mesma seção crítica, inclusive entre processos.
        Se a transformação falhar, nenhum dado é gravado.
        """

        if not callable(update):
            raise TypeError("update precisa ser uma função")
        with self._lock:
            current = self.load()
            updated = update(current)
            if not isinstance(updated, Mapping):
                raise IndexStoreValidationError("a transação precisa retornar um objeto de banco")
            return self.save(updated)

    def backup(self) -> Path:
        with self._lock:
            current = self._read_validated_database(self.path)
            self._refresh_backup_from_primary(current)
            return self.backup_path

    def recover(self) -> dict[str, Any]:
        with self._lock:
            # Nao sobrescreva um principal que pode pertencer a um schema futuro.
            try:
                self._read_validated_database(self.path)
            except FileNotFoundError:
                pass
            except UnsupportedIndexVersionError:
                raise
            except (json.JSONDecodeError, UnicodeDecodeError, IndexStoreValidationError):
                # Corrupcao/validacao do principal permite recuperacao explicita.
                pass

            # A validacao integral ocorre antes de tocar no principal.
            recovered = self._read_validated_database(self.backup_path)
            self._atomic_write(recovered)
            return recovered

    def _read_validated_database(self, path: Path) -> dict[str, Any]:
        """Le JSON e valida o schema sem modificar o arquivo de origem."""
        return self._normalise_database(self._read_json(path))

    def _refresh_backup_from_primary(self, current: Mapping[str, Any]) -> None:
        """Atualiza o backup apenas com um snapshot validado do principal."""
        self.backup_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            previous_backup = self._read_validated_database(self.backup_path)
        except FileNotFoundError:
            previous_backup = None
        except UnsupportedIndexVersionError:
            # Nao e seguro substituir um backup possivelmente valido de schema futuro.
            raise
        except (json.JSONDecodeError, UnicodeDecodeError, IndexStoreValidationError):
            # O principal foi validado; um backup comprovadamente invalido pode
            # ser reparado com um snapshot atomico do principal.
            previous_backup = None

        if previous_backup == current:
            return

        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f"{self.backup_path.stem}-", suffix=".tmp", dir=self.backup_path.parent
        )
        try:
            copied_file = os.fdopen(descriptor, "wb")
            descriptor = None
            with copied_file as copied:
                with self.path.open("rb") as source:
                    shutil.copyfileobj(source, copied)
                copied.flush()
                os.fsync(copied.fileno())
            shutil.copystat(self.path, temporary_name)
            with open(temporary_name, "rb+") as copied:
                os.fsync(copied.fileno())
            # Valide exatamente os bytes do snapshot antes de trocar o backup.
            self._read_validated_database(Path(temporary_name))
            os.replace(temporary_name, self.backup_path)
        finally:
            try:
                if descriptor is not None:
                    os.close(descriptor)
            finally:
                if os.path.exists(temporary_name):
                    os.unlink(temporary_name)

    def upsert(self, record: IndexRecord) -> dict[str, Any]:
        with self._lock:
            database = self.load()
            bucket = self._bucket(record.record_type)
            previous = next(
                (
                    item
                    for current_bucket in ("applications", "files", "folders")
                    for item in database[current_bucket]
                    if item.get("record_id") == record.record_id
                ),
                {},
            )
            for current_bucket in ("applications", "files", "folders"):
                database[current_bucket] = [
                    item for item in database[current_bucket]
                    if item.get("record_id") != record.record_id
                ]
            updated = record.to_dict()
            if previous:
                old_aliases = previous.get("aliases", [])
                if isinstance(old_aliases, list):
                    updated["aliases"] = list(dict.fromkeys([*old_aliases, *updated["aliases"]]))
                known_fields = {
                    "name", "path", "type", "record_type", "original_name", "extension",
                    "category", "size", "modified_at", "last_checked_at", "exists",
                    "validated_path", "aliases", "record_id",
                }
                for key, value in previous.items():
                    if key not in updated and key not in known_fields:
                        updated[key] = value
            database[bucket].append(updated)
            return self.save(database)

    def remove(self, record_id: str) -> bool:
        with self._lock:
            if isinstance(record_id, str):
                try:
                    record_id = str(UUID(record_id))
                except (ValueError, TypeError, AttributeError):
                    pass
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
        """Atualiza apenas o inventario de unidades, preservando arquivos."""
        with self._lock:
            database = self.load()
            unique = {}
            if isinstance(drives, Mapping):
                drives = (drives,)
            try:
                iterator = iter(drives)
            except TypeError as error:
                raise IndexStoreValidationError("drives precisa ser uma lista de objetos") from error
            for raw_drive in iterator:
                drive = self._normalise_drive(raw_drive)
                unique[drive["letter"]] = drive
            database["drives"] = list(unique.values())
            return self.save(database)

    def merge_roots(self, roots: Iterable[str | os.PathLike[str]]) -> dict[str, Any]:
        """Adiciona raizes absolutas sem duplicar caminhos equivalentes."""
        with self._lock:
            database = self.load()
            existing = {_normalise_path(root): root for root in database["roots"]}
            if isinstance(roots, (str, os.PathLike)):
                roots = (roots,)
            try:
                iterator = iter(roots)
            except TypeError as error:
                raise IndexStoreValidationError("roots precisa ser uma lista de caminhos") from error
            for root in iterator:
                value = _absolute_path(root)
                existing.setdefault(_normalise_path(value), value)
            database["roots"] = list(existing.values())
            return self.save(database)

    @staticmethod
    def _bucket(record_type: str) -> str:
        buckets = {"application": "applications", "folder": "folders", "file": "files"}
        try:
            return buckets[record_type]
        except (KeyError, TypeError) as error:
            raise IndexRecordValidationError("record_type desconhecido") from error

    @staticmethod
    def _normalise_drive(data: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(data, Mapping) or any(not isinstance(key, str) for key in data):
            raise IndexStoreValidationError("Cada unidade precisa ser um objeto com chaves string")
        drive = dict(data)
        letter = drive.get("letter")
        if not isinstance(letter, str) or not letter.strip() or "\x00" in letter:
            raise IndexStoreValidationError("Unidade precisa de letter nao vazia")
        drive["letter"] = letter.strip().upper().rstrip("\\")
        if not drive["letter"]:
            raise IndexStoreValidationError("Unidade precisa de letter nao vazia")
        for field_name, default in (("label", ""), ("drive_type", "unknown"), ("filesystem", "")):
            value = drive.get(field_name, default)
            if not isinstance(value, str) or "\x00" in value or (field_name == "drive_type" and not value.strip()):
                raise IndexStoreValidationError(f"{field_name} da unidade precisa ser string")
            drive[field_name] = value.strip() if field_name != "label" else value
        available = drive.get("available", False)
        if type(available) is not bool:
            raise IndexStoreValidationError("available da unidade precisa ser booleano")
        drive["available"] = available
        for field_name in ("total_bytes", "free_bytes"):
            value = drive.get(field_name)
            if value is not None and (type(value) is not int or value < 0):
                raise IndexStoreValidationError(f"{field_name} precisa ser inteiro nao negativo ou None")
            drive[field_name] = value
        return drive

    @staticmethod
    def _normalise_error(data: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(data, Mapping) or any(not isinstance(key, str) for key in data):
            raise IndexStoreValidationError("Cada erro precisa ser um objeto com chaves string")
        item = dict(data)
        for field_name in ("path", "type", "message"):
            value = item.get(field_name)
            if not isinstance(value, str) or not value.strip() or "\x00" in value:
                raise IndexStoreValidationError(f"Campo {field_name} do erro precisa ser string nao vazia")
        item["path"] = _absolute_path(item["path"])
        if "at" in item and item["at"] is not None and not isinstance(item["at"], str):
            raise IndexStoreValidationError("Campo at do erro precisa ser string ou None")
        return item

    @staticmethod
    def _migrate_legacy_v0(data: Mapping[str, Any]) -> dict[str, Any]:
        """Migra somente o envelope nao versionado conhecido, sem converter registros."""
        migrated = dict(data)
        migrated["version"] = SCHEMA_VERSION
        return migrated

    @staticmethod
    def _record_identity(record: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
        return (
            record["record_id"],
            _normalise_path(record["path"]),
            record["type"].casefold(),
            record["name"].casefold(),
            record["extension"].casefold(),
        )

    @staticmethod
    def _merge_duplicate_record(previous: dict[str, Any], current: dict[str, Any], source_keys: set[str]) -> dict[str, Any]:
        merged = dict(previous)
        known = {
            "record_id", "name", "path", "type", "record_type", "original_name", "extension",
            "category", "size", "modified_at", "last_checked_at", "exists", "validated_path", "aliases",
        }
        for key, value in current.items():
            if key == "aliases":
                if "aliases" in source_keys:
                    merged[key] = list(dict.fromkeys([*merged.get(key, []), *value]))
            elif key in known:
                if key in source_keys or key not in merged:
                    merged[key] = value
            elif key in merged and merged[key] != value:
                raise ConflictingIndexRecordError(
                    f"record_id {current['record_id']} tem metadados adicionais conflitantes"
                )
            else:
                merged[key] = value
        return merged

    @classmethod
    def _normalise_database(cls, data: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(data, Mapping):
            raise IndexStoreValidationError("Indice precisa ser um objeto JSON")
        if any(not isinstance(key, str) for key in data):
            raise IndexStoreValidationError("Chaves do indice precisam ser strings")

        raw = dict(data)
        version = raw.get("version", 0)
        if type(version) is not int or version < 0:
            raise InvalidIndexVersionError("version precisa ser um inteiro nao negativo")
        if version > SCHEMA_VERSION:
            raise UnsupportedIndexVersionError(
                f"Versao futura do indice nao suportada: {version}; arquivo preservado"
            )
        if version != SCHEMA_VERSION:
            if version not in LEGACY_SCHEMA_VERSIONS:
                raise InvalidIndexVersionError(f"Versao antiga desconhecida: {version}")
            raw = cls._migrate_legacy_v0(raw)

        # Parte dos dados originais para nao descartar campos de extensao ou
        # metadados que este codigo ainda nao interpreta.
        result = empty_database()
        result.update(raw)
        result["version"] = SCHEMA_VERSION

        last_scan = raw.get("last_scan")
        if last_scan is not None:
            if not isinstance(last_scan, str):
                raise IndexStoreValidationError("last_scan precisa ser timestamp ISO 8601 ou None")
            timestamp_value = last_scan[:-1] + "+00:00" if last_scan.endswith("Z") else last_scan
            try:
                datetime.fromisoformat(timestamp_value)
            except ValueError as error:
                raise IndexStoreValidationError("last_scan precisa ser timestamp ISO 8601 valido ou None") from error
        result["last_scan"] = last_scan

        raw_roots = raw.get("roots", [])
        if not isinstance(raw_roots, list):
            raise IndexStoreValidationError("roots precisa ser uma lista de caminhos")
        roots_by_key = {}
        for root in raw_roots:
            absolute = _absolute_path(root)
            roots_by_key.setdefault(_normalise_path(absolute), absolute)
        result["roots"] = list(roots_by_key.values())

        raw_drives = raw.get("drives", [])
        if not isinstance(raw_drives, list):
            raise IndexStoreValidationError("drives precisa ser uma lista")
        drives_by_letter = {}
        for drive in raw_drives:
            normalized = cls._normalise_drive(drive)
            drives_by_letter[normalized["letter"]] = normalized
        result["drives"] = list(drives_by_letter.values())

        raw_errors = raw.get("errors", [])
        if not isinstance(raw_errors, list):
            raise IndexStoreValidationError("errors precisa ser uma lista")
        result["errors"] = [cls._normalise_error(item) for item in raw_errors]

        expected_types = {
            "applications": "application",
            "files": "file",
            "folders": "folder",
        }
        seen_record_ids = {}
        normalized_buckets = {bucket: [] for bucket in expected_types}
        for bucket, expected_type in expected_types.items():
            raw_records = raw.get(bucket, [])
            if not isinstance(raw_records, list):
                raise IndexStoreValidationError(f"Campo {bucket} precisa ser uma lista")
            for raw_record in raw_records:
                if not isinstance(raw_record, Mapping):
                    raise IndexRecordValidationError(f"Cada registro em {bucket} precisa ser um objeto")
                record_input = dict(raw_record)
                if "record_type" not in record_input and "type" not in record_input:
                    # Bancos legados podiam derivar o tipo do bucket.
                    record_input["type"] = expected_type
                record = IndexRecord.from_dict(record_input)
                normalized_record = dict(record_input)
                normalized_record.update(record.to_dict())
                previous = seen_record_ids.get(record.record_id)
                if previous is not None:
                    if cls._record_identity(previous["record"]) != cls._record_identity(normalized_record):
                        raise ConflictingIndexRecordError(
                            f"record_id {record.record_id} identifica registros essenciais diferentes"
                        )
                if record.record_type != expected_type:
                    raise IndexRecordValidationError(
                        f"Registro do tipo {record.record_type} nao pertence ao bucket {bucket}"
                    )
                if previous is not None:
                    if previous["record"] == normalized_record:
                        continue
                    merged = cls._merge_duplicate_record(
                        previous["record"], normalized_record, set(raw_record.keys())
                    )
                    normalized_buckets[previous["bucket"]][previous["index"]] = merged
                    previous["record"] = merged
                    continue
                normalized_buckets[bucket].append(normalized_record)
                seen_record_ids[record.record_id] = {
                    "bucket": bucket,
                    "index": len(normalized_buckets[bucket]) - 1,
                    "record": normalized_record,
                }
            result[bucket] = normalized_buckets[bucket]
        return result

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        with path.open("r", encoding="utf-8") as source:
            data = json.load(source)
        if not isinstance(data, dict):
            raise IndexStoreValidationError("Indice precisa conter um objeto JSON")
        return data

    def _atomic_write(self, data: Mapping[str, Any]) -> None:
        """Substitui o destino usando um temporario sincronizado na mesma pasta.

        O conteudo do arquivo recebe fsync antes da substituicao. A durabilidade
        apos falha fisica ainda depende do sistema operacional, do sistema de
        arquivos e do hardware de armazenamento.
        """
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f"{self.path.stem}-", suffix=".tmp", dir=self.path.parent
        )
        owned_descriptor: int | None = descriptor
        try:
            output_file = os.fdopen(descriptor, "w", encoding="utf-8")
            owned_descriptor = None
            with output_file as output:
                json.dump(data, output, ensure_ascii=False, indent=2)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary_name, self.path)
        finally:
            try:
                if owned_descriptor is not None:
                    os.close(owned_descriptor)
            finally:
                if os.path.exists(temporary_name):
                    os.unlink(temporary_name)


def make_record(**kwargs: Any) -> IndexRecord:
    """Atalho para criar registros a partir do futuro indexador."""

    return IndexRecord(**kwargs)

