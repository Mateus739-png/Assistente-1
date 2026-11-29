"""Varredura local controlada para preencher o índice do Jarvis.

O indexador somente lê metadados. Ele não abre, executa, altera ou remove
arquivos. A interface pode consumir :class:`ScanProgress` através do callback
para exibir progresso e oferecer cancelamento.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import string
import threading
from typing import Callable, Iterable

from .indice_store import IndexRecord, IndexStore
from .unidades import DriveInfo, DriveMonitor, detect_drives, drive_dicts


logger = logging.getLogger(__name__)

DEFAULT_IGNORED_NAMES = frozenset({
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    "temp", "tmp", "cache", "caches", "$recycle.bin", "system volume information",
})
DEFAULT_IGNORED_PATH_PARTS = frozenset({
    "appdata\\local\\temp", "windows\\temp", "programdata\\microsoft\\windows\\wer",
})
PROTECTED_ROOT_NAMES = frozenset({
    "windows", "program files", "program files (x86)", "programdata", "recovery",
})
APPLICATION_EXTENSIONS = frozenset({".exe", ".lnk", ".appref-ms"})
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg"})
VIDEO_EXTENSIONS = frozenset({".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm"})
AUDIO_EXTENSIONS = frozenset({".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"})
DOCUMENT_EXTENSIONS = frozenset({".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".xls", ".xlsx", ".ppt", ".pptx"})


@dataclass(frozen=True)
class ScanProgress:
    roots: tuple[str, ...]
    current_path: str | None = None
    processed: int = 0
    discovered: int = 0
    skipped: int = 0
    errors: int = 0
    cancelled: bool = False


@dataclass(frozen=True)
class ScanConfig:
    roots: tuple[str, ...]
    ignored_names: frozenset[str] = DEFAULT_IGNORED_NAMES
    ignored_path_parts: frozenset[str] = DEFAULT_IGNORED_PATH_PARTS
    include_protected_roots: bool = False


ProgressCallback = Callable[[ScanProgress], None]


def available_disks() -> tuple[str, ...]:
    """Lista unidades disponíveis sem tentar acessar seu conteúdo."""

    return tuple(f"{drive.letter}:\\" for drive in detect_drives() if drive.available)


class FileIndexer:
    def __init__(self, store: IndexStore | None = None):
        self.store = store or IndexStore()

    def detect_drives(self) -> tuple[DriveInfo, ...]:
        """Atualiza metadados das unidades sem fazer varredura."""
        drives = detect_drives()
        self.store.update_drives(drive_dicts(drives))
        return drives

    def add_roots(self, roots: Iterable[str | os.PathLike[str]]) -> dict:
        """Registra raízes selecionadas pelo usuário sem iniciar a indexação."""
        return self.store.merge_roots(roots)

    def start_drive_monitor(self, callback=None, *, interval: float = 2.0) -> DriveMonitor:
        """Monitora conexão/remoção e atualiza apenas metadados do índice."""
        def on_change(drives):
            self.store.update_drives(drive_dicts(drives))
            if callback:
                callback(drives)

        monitor = DriveMonitor(on_change, interval=interval)
        monitor.start()
        return monitor

    def scan(
        self,
        roots: Iterable[str | os.PathLike[str]],
        *,
        cancel_event: threading.Event | None = None,
        progress_callback: ProgressCallback | None = None,
        incremental: bool = True,
        include_protected_roots: bool = False,
        ignored_names: frozenset[str] | None = None,
        ignored_path_parts: frozenset[str] | None = None,
    ) -> dict:
        config = self._config(
            roots,
            include_protected_roots=include_protected_roots,
            ignored_names=ignored_names,
            ignored_path_parts=ignored_path_parts,
        )
        cancel_event = cancel_event or threading.Event()
        previous = self.store.load()
        records_by_id = self._previous_records(previous)
        selected_roots = tuple(Path(root) for root in config.roots)
        selected_ids = set()
        errors = []
        processed = discovered = skipped = 0

        def report(path=None):
            if progress_callback:
                progress_callback(ScanProgress(
                    roots=config.roots,
                    current_path=str(path) if path else None,
                    processed=processed,
                    discovered=discovered,
                    skipped=skipped,
                    errors=len(errors),
                    cancelled=cancel_event.is_set(),
                ))

        for root in selected_roots:
            if cancel_event.is_set():
                break
            if not root.is_dir():
                errors.append(self._error(root, "root_not_accessible", "Raiz não encontrada ou não é uma pasta"))
                report(root)
                continue
            stack = [root]
            while stack and not cancel_event.is_set():
                directory = stack.pop()
                if self._ignored(directory, config):
                    skipped += 1
                    continue
                try:
                    entries = list(os.scandir(directory))
                except (PermissionError, OSError) as error:
                    errors.append(self._error(directory, type(error).__name__, str(error)))
                    skipped += 1
                    report(directory)
                    continue

                for entry in entries:
                    if cancel_event.is_set():
                        break
                    path = Path(entry.path)
                    processed += 1
                    report(path)
                    if self._ignored(path, config):
                        skipped += 1
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError as error:
                        errors.append(self._error(path, type(error).__name__, str(error)))
                        skipped += 1
                        continue
                    if is_dir:
                        stack.append(path)
                        record = self._record_for(path, "folder")
                    else:
                        try:
                            if entry.is_symlink():
                                skipped += 1
                                continue
                            record = self._record_for(path, "application" if path.suffix.casefold() in APPLICATION_EXTENSIONS else "file")
                        except (PermissionError, OSError) as error:
                            errors.append(self._error(path, type(error).__name__, str(error)))
                            skipped += 1
                            continue
                    records_by_id[record.record_id] = record.to_dict()
                    selected_ids.add(record.record_id)
                    discovered += 1

        # Uma varredura incompleta nao consegue provar que registros nao vistos
        # foram removidos: cancelamento, raiz indisponivel ou erro de permissao
        # devem preservar o estado anterior ate uma passada completa.
        if incremental and not cancel_event.is_set() and not errors:
            for record_id, raw in list(records_by_id.items()):
                path = Path(raw["path"])
                if self._inside_any(path, selected_roots) and record_id not in selected_ids:
                    raw["exists"] = False
                    raw["validated_path"] = False
                    raw["last_checked_at"] = self._now()

        database = self._compose(previous, records_by_id, config.roots, errors, cancelled=cancel_event.is_set())
        self.store.save(database)
        report()
        return database

    def start_background(self, roots: Iterable[str | os.PathLike[str]], **kwargs) -> "ScanJob":
        if isinstance(roots, (str, os.PathLike)):
            roots = (roots,)
        job = ScanJob(self, tuple(roots), kwargs)
        job.start()
        return job

    @staticmethod
    def _config(roots, *, include_protected_roots=False, ignored_names=None, ignored_path_parts=None) -> ScanConfig:
        normalised = []
        for root in roots:
            path = Path(root).expanduser().resolve()
            if str(path).casefold() not in {item.casefold() for item in normalised}:
                if not include_protected_roots and FileIndexer._is_protected_root(path):
                    raise ValueError(f"Raiz protegida exige autorizacao explicita: {path}")
                normalised.append(str(path))
        if not normalised:
            raise ValueError("Selecione pelo menos uma raiz para a varredura")
        return ScanConfig(
            tuple(normalised),
            ignored_names=DEFAULT_IGNORED_NAMES if ignored_names is None else frozenset(ignored_names),
            ignored_path_parts=DEFAULT_IGNORED_PATH_PARTS if ignored_path_parts is None else frozenset(ignored_path_parts),
            include_protected_roots=include_protected_roots,
        )

    @staticmethod
    def _is_protected_root(path: Path) -> bool:
        if path.name.casefold() in PROTECTED_ROOT_NAMES:
            return True
        protected_values = (
            os.environ.get("WINDIR") or os.environ.get("SystemRoot"),
            os.environ.get("ProgramFiles"),
            os.environ.get("ProgramFiles(x86)"),
            os.environ.get("ProgramW6432"),
            os.environ.get("ProgramData"),
        )
        candidate = os.path.normcase(os.path.abspath(str(path))).rstrip(os.sep)
        for value in protected_values:
            if not value:
                continue
            protected = os.path.normcase(os.path.abspath(os.path.expandvars(value))).rstrip(os.sep)
            if candidate == protected or candidate.startswith(protected + os.sep):
                return True
        return False

    @staticmethod
    def _previous_records(database):
        result = {}
        for bucket in ("applications", "files", "folders"):
            for raw in database.get(bucket, []):
                if isinstance(raw, dict) and raw.get("record_id") and raw.get("path"):
                    result[raw["record_id"]] = dict(raw)
        return result

    @staticmethod
    def _record_for(path: Path, record_type: str) -> IndexRecord:
        stat = path.stat()
        return IndexRecord(
            name=path.name,
            original_name=path.name,
            path=str(path),
            record_type=record_type,
            extension=path.suffix.casefold(),
            category=FileIndexer._category(path, record_type),
            size=None if record_type == "folder" else stat.st_size,
            modified_at=datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
            last_checked_at=FileIndexer._now(),
            exists=True,
            validated_path=True,
        )

    @staticmethod
    def _category(path: Path, record_type: str) -> str:
        if record_type == "folder":
            return "folder"
        extension = path.suffix.casefold()
        if extension in APPLICATION_EXTENSIONS:
            return "application"
        if extension in IMAGE_EXTENSIONS:
            return "image"
        if extension in VIDEO_EXTENSIONS:
            return "video"
        if extension in AUDIO_EXTENSIONS:
            return "audio"
        if extension in DOCUMENT_EXTENSIONS:
            return "document"
        return "other"

    @staticmethod
    def _inside_any(path: Path, roots: tuple[Path, ...]) -> bool:
        for root in roots:
            try:
                path.relative_to(root)
                return True
            except ValueError:
                continue
        return False

    @staticmethod
    def _ignored(path: Path, config: ScanConfig) -> bool:
        parts = [part.casefold() for part in path.parts]
        if any(part in config.ignored_names for part in parts[-2:]):
            return True
        normal = str(path).casefold().replace("/", "\\")
        if any(part in normal for part in config.ignored_path_parts):
            return True
        if not config.include_protected_roots and path.name.casefold() in PROTECTED_ROOT_NAMES:
            return True
        return False

    @staticmethod
    def _error(path, error_type, message):
        return {"path": str(path), "type": error_type, "message": message, "at": FileIndexer._now()}

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _compose(previous, records_by_id, roots, errors, *, cancelled):
        database = {key: list(value) if isinstance(value, list) else value for key, value in previous.items()}
        database["roots"] = list(dict.fromkeys([*previous.get("roots", []), *roots]))
        database["last_scan"] = FileIndexer._now()
        database["errors"] = errors
        database["applications"] = []
        database["files"] = []
        database["folders"] = []
        for record in records_by_id.values():
            bucket = {"application": "applications", "folder": "folders"}.get(record.get("type", record.get("record_type")), "files")
            database[bucket].append(record)
        return database


class ScanJob:
    """Controle de uma varredura em segundo plano."""

    def __init__(self, indexer: FileIndexer, roots: tuple, kwargs: dict):
        self.cancel_event = threading.Event()
        self.done_event = threading.Event()
        self.result = None
        self.error = None
        self._indexer = indexer
        self._roots = roots
        self._kwargs = dict(kwargs)
        self._thread = threading.Thread(target=self._run, name="jarvis-index-scan", daemon=True)

    def start(self):
        self._thread.start()
        return self

    def cancel(self):
        self.cancel_event.set()

    def join(self, timeout: float | None = None):
        self._thread.join(timeout)
        return self.result

    @property
    def done(self):
        return self.done_event.is_set()

    def _run(self):
        try:
            self._kwargs["cancel_event"] = self.cancel_event
            self.result = self._indexer.scan(self._roots, **self._kwargs)
        except Exception as error:
            self.error = error
            logger.exception("Falha na varredura do índice")
        finally:
            self.done_event.set()

