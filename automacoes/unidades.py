"""Detecção de unidades de armazenamento sem iniciar varreduras."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import ctypes
import os
from pathlib import Path
import shutil
import string
import threading
import time
from typing import Any


DRIVE_TYPES = {
    0: "unknown",
    1: "no_root",
    2: "removable",
    3: "fixed",
    4: "remote",
    5: "cdrom",
    6: "ramdisk",
}


@dataclass(frozen=True)
class DriveInfo:
    letter: str
    label: str = ""
    drive_type: str = "unknown"
    available: bool = False
    total_bytes: int | None = None
    free_bytes: int | None = None
    filesystem: str = ""

    @property
    def removable(self) -> bool:
        return self.drive_type in {"removable", "cdrom"}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _windows_letters() -> tuple[str, ...]:
    if os.name != "nt":
        return ()
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
    except (AttributeError, OSError):
        return ()
    return tuple(f"{letter}:\\" for index, letter in enumerate(string.ascii_uppercase) if mask & (1 << index))


def _query_windows_drive(letter: str) -> DriveInfo:
    root = f"{letter.rstrip(':\\')}:\\"
    drive_type_value = 0
    label = ""
    filesystem = ""
    total = free = None
    try:
        kernel32 = ctypes.windll.kernel32
        drive_type_value = int(kernel32.GetDriveTypeW(root))
        volume_buffer = ctypes.create_unicode_buffer(261)
        filesystem_buffer = ctypes.create_unicode_buffer(261)
        serial = ctypes.c_uint32()
        maximum_component = ctypes.c_uint32()
        flags = ctypes.c_uint32()
        if kernel32.GetVolumeInformationW(
            root,
            volume_buffer,
            len(volume_buffer),
            ctypes.byref(serial),
            ctypes.byref(maximum_component),
            ctypes.byref(flags),
            filesystem_buffer,
            len(filesystem_buffer),
        ):
            label = volume_buffer.value
            filesystem = filesystem_buffer.value
        available_value = ctypes.c_ulonglong()
        total_value = ctypes.c_ulonglong()
        free_value = ctypes.c_ulonglong()
        if kernel32.GetDiskFreeSpaceExW(
            root,
            ctypes.byref(available_value),
            ctypes.byref(total_value),
            ctypes.byref(free_value),
        ):
            total = int(total_value.value)
            free = int(free_value.value)
    except (AttributeError, OSError, TypeError):
        pass
    path = Path(root)
    available = path.exists()
    return DriveInfo(root[:2], label, DRIVE_TYPES.get(drive_type_value, "unknown"), available, total, free, filesystem)


def _fallback_drives() -> tuple[DriveInfo, ...]:
    result = []
    if os.name == "nt":
        letters = [f"{letter}:\\" for letter in string.ascii_uppercase if Path(f"{letter}:\\").exists()]
    else:
        letters = [str(Path.cwd().anchor or Path.cwd())]
    for raw in letters:
        path = Path(raw)
        try:
            usage = shutil.disk_usage(path)
            total, free = usage.total, usage.free
            available = True
        except (OSError, ValueError):
            total = free = None
            available = path.exists()
        result.append(DriveInfo(path.drive or str(path), "", "fixed", available, total, free, ""))
    return tuple(result)


def detect_drives() -> tuple[DriveInfo, ...]:
    """Consulta unidades atuais sem acessar seus diretórios."""

    letters = _windows_letters()
    if letters:
        return tuple(_query_windows_drive(letter) for letter in letters)
    return _fallback_drives()


def drive_dicts(drives: tuple[DriveInfo, ...] | None = None) -> list[dict[str, Any]]:
    return [drive.to_dict() for drive in (detect_drives() if drives is None else drives)]


class DriveMonitor:
    """Monitora mudanças de unidades sem iniciar indexação automática."""

    def __init__(self, callback, *, interval: float = 2.0):
        self.callback = callback
        self.interval = max(0.25, float(interval))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last: tuple[DriveInfo, ...] | None = None

    def start(self) -> "DriveMonitor":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="jarvis-drive-monitor", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout: float | None = 2.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            current = detect_drives()
            if self._last is None or current != self._last:
                self._last = current
                self.callback(current)
            self._stop.wait(self.interval)
