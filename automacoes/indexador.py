"""Varredura local controlada para preencher o índice do Jarvis.

O indexador somente lê metadados. Ele não abre, executa, altera ou remove
arquivos. A interface pode consumir :class:`ScanProgress` através do callback
para exibir progresso e oferecer cancelamento.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import logging
import os
from pathlib import Path
import string
import threading
from typing import Callable, Iterable
import uuid

from .indice_store import IndexRecord, IndexStore
from .unidades import DriveInfo, DriveMonitor, detect_drives, drive_dicts


logger = logging.getLogger(__name__)

_ACTIVE_SCAN_JOBS: dict[str, dict[str, "ScanJob"]] = {}
_ACTIVE_SCAN_JOBS_LOCK = threading.RLock()


class ScanJobState(str, Enum):
    PENDING = "pendente"
    RUNNING = "executando"
    CANCELLING = "cancelando"
    COMPLETED = "concluida"
    CANCELLED = "cancelada"
    FAILED = "falhou"


class OverlappingScanError(RuntimeError):
    """Uma tarefa ativa já cobre uma das raízes solicitadas."""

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
        _on_commit_started: Callable[[], None] | None = None,
    ) -> dict:
        config = self._config(
            roots,
            include_protected_roots=include_protected_roots,
            ignored_names=ignored_names,
            ignored_path_parts=ignored_path_parts,
        )
        cancel_event = cancel_event or threading.Event()
        initial = self.store.load()
        initial_records = self._previous_records(initial)
        selected_roots = tuple(Path(root) for root in config.roots)
        observed_records = {}
        observed_paths = {}
        examined_directories = set()
        unexamined_paths = set()
        errors = []
        processed = discovered = skipped = 0
        callback_enabled = True

        def report(path=None):
            nonlocal callback_enabled
            if progress_callback and callback_enabled:
                try:
                    progress_callback(ScanProgress(
                        roots=config.roots,
                        current_path=str(path) if path else None,
                        processed=processed,
                        discovered=discovered,
                        skipped=skipped,
                        errors=len(errors),
                        cancelled=cancel_event.is_set(),
                    ))
                except Exception:
                    # A callback is advisory; it must not abort a scan or make
                    # a committed index appear to have failed.
                    callback_enabled = False
                    logger.exception("Callback de progresso do indexador falhou; desativando-o")

        for root in selected_roots:
            if cancel_event.is_set():
                break
            if not root.is_dir():
                errors.append(self._error(root, "root_not_accessible", "Raiz não encontrada ou não é uma pasta"))
                unexamined_paths.add(self._path_key(root))
                report(root)
                continue
            stack = [root]
            while stack and not cancel_event.is_set():
                directory = stack.pop()
                if self._ignored(directory, config):
                    skipped += 1
                    unexamined_paths.add(self._path_key(directory))
                    continue
                try:
                    directory_complete = True
                    with os.scandir(directory) as entries:
                        for entry in entries:
                            if cancel_event.is_set():
                                directory_complete = False
                                break
                            path = Path(entry.path)
                            processed += 1
                            report(path)
                            if self._ignored(path, config):
                                skipped += 1
                                unexamined_paths.add(self._path_key(path))
                                continue
                            try:
                                is_dir = entry.is_dir(follow_symlinks=False)
                            except OSError as error:
                                errors.append(self._error(path, type(error).__name__, str(error)))
                                skipped += 1
                                unexamined_paths.add(self._path_key(path))
                                continue
                            if is_dir:
                                # Traverse even if its metadata cannot be read;
                                # the failed path remains protected from stale marking.
                                stack.append(path)
                                record_type = "folder"
                            else:
                                try:
                                    if entry.is_symlink():
                                        skipped += 1
                                        unexamined_paths.add(self._path_key(path))
                                        continue
                                except OSError as error:
                                    errors.append(self._error(path, type(error).__name__, str(error)))
                                    skipped += 1
                                    unexamined_paths.add(self._path_key(path))
                                    continue
                                record_type = (
                                    "application"
                                    if path.suffix.casefold() in APPLICATION_EXTENSIONS
                                    else "file"
                                )
                            try:
                                record = self._record_for(path, record_type)
                            except (PermissionError, OSError) as error:
                                errors.append(self._error(path, type(error).__name__, str(error)))
                                skipped += 1
                                unexamined_paths.add(self._path_key(path))
                                continue
                            raw = record.to_dict()
                            observed_records[record.record_id] = raw
                            observed_paths[self._path_key(path)] = record.record_type
                            discovered += 1
                    if directory_complete and not cancel_event.is_set():
                        examined_directories.add(self._path_key(directory))
                except (PermissionError, OSError) as error:
                    errors.append(self._error(directory, type(error).__name__, str(error)))
                    skipped += 1
                    unexamined_paths.add(self._path_key(directory))
                    report(directory)

        def commit(latest):
            # Resolve the scan against the newest database while IndexStore
            # holds its reentrant thread/process lock for the whole transaction.
            latest_records = self._previous_records(latest)
            merged_records = dict(latest_records)

            for record_id, scanned in observed_records.items():
                initial_record = initial_records.get(record_id)
                current_record = latest_records.get(record_id)
                if initial_record is not None and current_record is None:
                    # A concurrent remove wins over an older scan snapshot.
                    continue
                if current_record is not None:
                    if initial_record is not None and current_record != initial_record:
                        # Preserve a concurrent update; the scan did not own it.
                        continue
                    if initial_record is None:
                        # This record was added after the scan snapshot.
                        continue
                    merged_records[record_id] = self._merge_scanned_record(current_record, scanned)
                elif initial_record is None:
                    merged_records[record_id] = dict(scanned)

            cancelled_at_commit = cancel_event.is_set()
            if incremental and not cancelled_at_commit:
                missing_folders = self._confirmed_missing_folders(
                    initial_records,
                    latest_records,
                    observed_records,
                    observed_paths,
                    examined_directories,
                    unexamined_paths,
                    selected_roots,
                )
                for record_id, initial_record in initial_records.items():
                    current_record = latest_records.get(record_id)
                    if current_record is None or current_record != initial_record:
                        # Concurrent removals and updates are never reverted.
                        continue
                    if record_id in observed_records:
                        continue
                    path = Path(initial_record["path"])
                    if not self._inside_any(path, selected_roots):
                        continue
                    path_key = self._path_key(path)
                    if self._under_any_path(path_key, unexamined_paths):
                        continue
                    parent_key = self._path_key(path.parent)
                    has_evidence = (
                        path_key in observed_paths
                        or parent_key in examined_directories
                        or self._under_any_path(path_key, missing_folders)
                    )
                    if not has_evidence:
                        continue
                    stale = dict(current_record)
                    stale["exists"] = False
                    stale["validated_path"] = False
                    stale["last_checked_at"] = self._now()
                    merged_records[record_id] = stale

            # Keep errors added concurrently after the scan snapshot, while
            # replacing the snapshot's old error list with this scan's outcome.
            initial_errors = initial.get("errors", [])
            latest_errors = latest.get("errors", [])
            concurrent_errors = [item for item in latest_errors if item not in initial_errors]
            merged_errors = []
            for item in [*concurrent_errors, *errors]:
                if item not in merged_errors:
                    merged_errors.append(item)
            return self._compose(
                latest,
                merged_records,
                config.roots,
                merged_errors,
                cancelled=cancelled_at_commit,
            )

        if _on_commit_started is not None:
            _on_commit_started()
        database = self.store.transact(commit)
        report()
        return database

    def start_background(self, roots: Iterable[str | os.PathLike[str]], **kwargs) -> "ScanJob":
        if isinstance(roots, (str, os.PathLike)):
            roots = (roots,)
        completion_callback = kwargs.pop("completion_callback", None)
        if completion_callback is not None and not callable(completion_callback):
            raise TypeError("completion_callback precisa ser uma função")
        config = self._config(
            roots,
            include_protected_roots=kwargs.get("include_protected_roots", False),
            ignored_names=kwargs.get("ignored_names"),
            ignored_path_parts=kwargs.get("ignored_path_parts"),
        )
        normalized_roots = config.roots
        store_key = os.path.normcase(os.path.abspath(os.fspath(self.store.path)))
        job = ScanJob(self, normalized_roots, kwargs, completion_callback=completion_callback, store_key=store_key)
        with _ACTIVE_SCAN_JOBS_LOCK:
            active = _ACTIVE_SCAN_JOBS.setdefault(store_key, {})
            for current in active.values():
                if current.done:
                    continue
                overlapping = next(
                    (
                        (new_root, old_root)
                        for new_root in normalized_roots
                        for old_root in current.roots
                        if self._roots_overlap(new_root, old_root)
                    ),
                    None,
                )
                if overlapping is not None:
                    raise OverlappingScanError(
                        f"Já existe uma indexação ativa em uma raiz sobreposta: {overlapping[1]}"
                    )
            active[job.task_id] = job
            try:
                job.start()
            except Exception:
                active.pop(job.task_id, None)
                if not active:
                    _ACTIVE_SCAN_JOBS.pop(store_key, None)
                raise
        return job

    @property
    def active_jobs(self) -> tuple["ScanJob", ...]:
        store_key = os.path.normcase(os.path.abspath(os.fspath(self.store.path)))
        with _ACTIVE_SCAN_JOBS_LOCK:
            return tuple(job for job in _ACTIVE_SCAN_JOBS.get(store_key, {}).values() if not job.done)

    @staticmethod
    def _roots_overlap(first: str, second: str) -> bool:
        first_key = os.path.normcase(os.path.abspath(os.path.normpath(first)))
        second_key = os.path.normcase(os.path.abspath(os.path.normpath(second)))
        try:
            common = os.path.commonpath((first_key, second_key))
        except (OSError, ValueError):
            return False
        return common == first_key or common == second_key

    @staticmethod
    def _release_job(job: "ScanJob") -> None:
        with _ACTIVE_SCAN_JOBS_LOCK:
            active = _ACTIVE_SCAN_JOBS.get(job.store_key)
            if active is None:
                return
            active.pop(job.task_id, None)
            if not active:
                _ACTIVE_SCAN_JOBS.pop(job.store_key, None)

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
    def _path_key(path) -> str:
        return os.path.normcase(os.path.abspath(os.path.normpath(os.fspath(path))))

    @staticmethod
    def _is_within_key(path_key: str, prefix_key: str) -> bool:
        try:
            return os.path.commonpath((path_key, prefix_key)) == prefix_key
        except (OSError, ValueError):
            return False

    @classmethod
    def _under_any_path(cls, path_key: str, prefixes) -> bool:
        return any(cls._is_within_key(path_key, prefix) for prefix in prefixes)

    @classmethod
    def _confirmed_missing_folders(
        cls,
        initial_records,
        latest_records,
        observed_records,
        observed_paths,
        examined_directories,
        unexamined_paths,
        selected_roots,
    ) -> set[str]:
        """Return old folder paths proven absent by a complete parent listing.

        A proven missing folder also proves its descendants unavailable, even
        though those descendants could not themselves be enumerated.
        """

        candidates = []
        for record_id, raw in initial_records.items():
            if raw.get("type", raw.get("record_type")) != "folder":
                continue
            if latest_records.get(record_id) != raw:
                continue
            path = Path(raw["path"])
            if not cls._inside_any(path, selected_roots):
                continue
            path_key = cls._path_key(path)
            if cls._under_any_path(path_key, unexamined_paths):
                continue
            if record_id in observed_records and observed_records[record_id].get("type") == "folder":
                continue
            candidates.append((path_key, cls._path_key(path.parent)))

        missing = set()
        changed = True
        while changed:
            changed = False
            for path_key, parent_key in candidates:
                if path_key in missing:
                    continue
                seen_type = observed_paths.get(path_key)
                directly_proven = (
                    (seen_type is not None and seen_type != "folder")
                    or (seen_type is None and parent_key in examined_directories)
                )
                nested_under_missing = any(
                    prefix != path_key and cls._is_within_key(path_key, prefix)
                    for prefix in missing
                )
                if directly_proven or nested_under_missing:
                    missing.add(path_key)
                    changed = True
        return missing

    @staticmethod
    def _merge_scanned_record(current, scanned):
        """Apply scanned filesystem facts while retaining user metadata."""

        merged = dict(scanned)
        aliases = current.get("aliases", [])
        scanned_aliases = scanned.get("aliases", [])
        if isinstance(aliases, list) and isinstance(scanned_aliases, list):
            merged["aliases"] = list(dict.fromkeys([*aliases, *scanned_aliases]))
        for key, value in current.items():
            if key not in merged:
                merged[key] = value
        return merged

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

    def __init__(
        self,
        indexer: FileIndexer,
        roots: tuple,
        kwargs: dict,
        *,
        completion_callback: Callable[["ScanJob"], None] | None = None,
        store_key: str | None = None,
    ):
        self.task_id = str(uuid.uuid4())
        self.roots = tuple(roots)
        self.cancel_event = threading.Event()
        self.done_event = threading.Event()
        self.result = None
        self.error = None
        self._indexer = indexer
        self._roots = self.roots
        self._kwargs = dict(kwargs)
        self._completion_callback = completion_callback
        self.store_key = store_key or os.path.normcase(os.path.abspath(os.fspath(indexer.store.path)))
        self._state = ScanJobState.PENDING
        self._state_lock = threading.RLock()
        self._started = False
        self._finalized = False
        self._completion_called = False
        self._commit_started = False
        self._thread = threading.Thread(target=self._run, name="jarvis-index-scan", daemon=True)

    def start(self):
        with self._state_lock:
            if self._started:
                raise RuntimeError("A tarefa de indexação já foi iniciada")
            self._started = True
            if self._state == ScanJobState.PENDING:
                self._state = ScanJobState.RUNNING
        try:
            self._thread.start()
        except Exception as error:
            self.error = error
            self._finish(ScanJobState.FAILED)
            raise
        return self

    def cancel(self):
        with self._state_lock:
            if self._state not in {ScanJobState.PENDING, ScanJobState.RUNNING} or self._commit_started:
                return False
            self.cancel_event.set()
            self._state = ScanJobState.CANCELLING
            return True

    def join(self, timeout: float | None = None):
        self._thread.join(timeout)
        return self.result

    @property
    def done(self):
        return self.done_event.is_set()

    @property
    def state(self) -> ScanJobState:
        with self._state_lock:
            return self._state

    def _finish(self, state: ScanJobState):
        with self._state_lock:
            if self._finalized:
                return False
            if state == ScanJobState.COMPLETED and self._state == ScanJobState.CANCELLING:
                state = ScanJobState.CANCELLED
            self._state = state
            self._finalized = True
            self.done_event.set()

        self._indexer._release_job(self)
        if self._completion_callback is not None:
            with self._state_lock:
                if self._completion_called:
                    return True
                self._completion_called = True
            try:
                self._completion_callback(self)
            except Exception:
                logger.exception("Callback de conclusão da indexação falhou")
        return True

    def _mark_commit_started(self):
        with self._state_lock:
            self._commit_started = True

    def _run(self):
        terminal_state = ScanJobState.COMPLETED
        try:
            if self.cancel_event.is_set():
                terminal_state = ScanJobState.CANCELLED
                return
            self._kwargs["cancel_event"] = self.cancel_event
            self._kwargs["_on_commit_started"] = self._mark_commit_started
            self.result = self._indexer.scan(self._roots, **self._kwargs)
            if self.cancel_event.is_set():
                terminal_state = ScanJobState.CANCELLED
        except Exception as error:
            self.error = error
            terminal_state = ScanJobState.FAILED
            logger.exception("Falha na varredura do índice")
        finally:
            self._finish(terminal_state)

