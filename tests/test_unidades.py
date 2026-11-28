import time

from automacoes.indice_store import IndexStore, IndexRecord
from automacoes.indexador import FileIndexer
from automacoes.unidades import DriveInfo, DriveMonitor


def test_drive_info_identifies_removable_units():
    drive = DriveInfo("E:", "BACKUP", "removable", True, 1000, 400, "exFAT")
    assert drive.removable is True
    assert drive.to_dict()["label"] == "BACKUP"


def test_detect_drives_persists_metadata_without_scanning(monkeypatch, tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    indexer = FileIndexer(store)
    drives = (
        DriveInfo("C:", "Windows", "fixed", True, 100, 50, "NTFS"),
        DriveInfo("E:", "Pendrive", "removable", True, 20, 10, "exFAT"),
    )
    monkeypatch.setattr("automacoes.indexador.detect_drives", lambda: drives)

    found = indexer.detect_drives()
    data = store.load()

    assert found == drives
    assert {item["letter"] for item in data["drives"]} == {"C:", "E:"}
    assert data["applications"] == []


def test_unavailable_drive_is_persisted_without_deleting_records(monkeypatch, tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    record_path = tmp_path / "E" / "arquivo.txt"
    store.upsert(IndexRecord(
        name="arquivo.txt", path=str(record_path), record_type="file",
        exists=False, validated_path=False,
    ))
    indexer = FileIndexer(store)
    drives = (DriveInfo("E:", "Pendrive", "removable", False, None, None, ""),)
    monkeypatch.setattr("automacoes.indexador.detect_drives", lambda: drives)

    indexer.detect_drives()
    data = store.load()

    assert data["drives"][0]["available"] is False
    assert len(data["files"]) == 1


def test_reconnect_updates_status_without_duplicate_drive_or_roots(monkeypatch, tmp_path):
    store = IndexStore(tmp_path / "indice.json")
    indexer = FileIndexer(store)
    connected = (DriveInfo("E:", "Pendrive", "removable", True, 20, 10, "exFAT"),)
    disconnected = (DriveInfo("E:", "Pendrive", "removable", False, None, None, ""),)
    monkeypatch.setattr("automacoes.indexador.detect_drives", lambda: connected)
    indexer.detect_drives()
    monkeypatch.setattr("automacoes.indexador.detect_drives", lambda: disconnected)
    indexer.detect_drives()
    indexer.add_roots(["E:\\", "E:\\"])

    data = store.load()
    assert len(data["drives"]) == 1
    assert data["drives"][0]["available"] is False
    assert len(data["roots"]) == 1


def test_drive_query_failure_keeps_metadata_available(monkeypatch):
    import automacoes.unidades as unidades

    monkeypatch.setattr(unidades, "_windows_letters", lambda: ())
    monkeypatch.setattr(unidades, "os", type("OS", (), {"name": "posix"})())
    # O fallback continua retornando uma estrutura mesmo sem APIs Windows.
    result = unidades.detect_drives()
    assert result


def test_drive_monitor_reports_reconnect_without_scanning(monkeypatch):
    import automacoes.unidades as unidades

    states = [
        (DriveInfo("E:", "USB", "removable", False),),
        (DriveInfo("E:", "USB", "removable", True),),
    ]
    monkeypatch.setattr(unidades, "detect_drives", lambda: states.pop(0) if states else (DriveInfo("E:", "USB", "removable", True),))
    changes = []
    monitor = DriveMonitor(changes.append, interval=0.25).start()
    for _ in range(20):
        if len(changes) >= 2:
            break
        time.sleep(0.03)
    monitor.stop()

    assert len(changes) >= 2
    assert changes[0][0].available is False
    assert changes[1][0].available is True
