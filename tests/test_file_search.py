from automacoes.file_search import FileSearchEngine
from automacoes.indice_store import IndexRecord, IndexStore


def _store(tmp_path):
    return IndexStore(tmp_path / "indice.json")


def test_search_exact_partial_stem_and_extension(tmp_path):
    root = tmp_path / "D Drive" / "Projetos"
    root.mkdir(parents=True)
    primary = root / "primary keys.txt"
    config = root / "configuration.json"
    primary.write_text("x", encoding="utf-8")
    config.write_text("{}", encoding="utf-8")
    store = _store(tmp_path)
    store.upsert(IndexRecord(name=primary.name, path=str(primary), category="other", validated_path=True))
    store.upsert(IndexRecord(name=config.name, path=str(config), category="other", validated_path=True))
    engine = FileSearchEngine(store)

    assert engine.search("primary keys.txt")[0].matched_by == "exact"
    assert engine.search("primary keys")[0].path == primary.resolve()
    assert engine.search(extension="json")[0].path == config.resolve()


def test_search_approximate_typo_and_folder_filter(tmp_path):
    folder = tmp_path / "Projetos"
    folder.mkdir()
    target = folder / "configuration.json"
    target.write_text("{}", encoding="utf-8")
    store = _store(tmp_path)
    store.upsert(IndexRecord(name=folder.name, path=str(folder), record_type="folder", category="folder", validated_path=True))
    store.upsert(IndexRecord(name=target.name, path=str(target), category="document", validated_path=True))
    engine = FileSearchEngine(store)

    approximate = engine.search("configuartion.json")
    folders = engine.search("projetos", record_type="folder")
    assert approximate[0].path == target.resolve()
    assert approximate[0].matched_by == "approximate"
    assert folders[0].path == folder.resolve()


def test_search_filters_drive_and_root_without_reading_file_contents(tmp_path):
    drive = tmp_path / "E"
    other = tmp_path / "C"
    drive.mkdir()
    other.mkdir()
    first = drive / "config.json"
    second = other / "config.json"
    first.write_text("secret", encoding="utf-8")
    second.write_text("secret", encoding="utf-8")
    store = _store(tmp_path)
    for item in (first, second):
        store.upsert(IndexRecord(name=item.name, path=str(item), extension=".json", validated_path=True))
    engine = FileSearchEngine(store)

    result = engine.search("config", drive=drive.drive or drive.anchor, root=drive)
    assert len(result) == 1
    assert result[0].path == first.resolve()


def test_disconnected_records_are_preserved_but_hidden_by_default(tmp_path):
    missing = tmp_path / "E" / "old.txt"
    store = _store(tmp_path)
    store.upsert(IndexRecord(name="old.txt", path=str(missing), exists=False, validated_path=False))
    engine = FileSearchEngine(store)

    assert engine.search("old.txt") == []
    result = engine.search("old.txt", include_unavailable=True)
    assert len(result) == 1
    assert result[0].exists is False


def test_search_can_limit_results_to_available_removable_drives(monkeypatch, tmp_path):
    usb = tmp_path / "usb" / "Primary key.txt"
    fixed = tmp_path / "fixed" / "Primary key.txt"
    usb.parent.mkdir(parents=True)
    fixed.parent.mkdir(parents=True)
    usb.write_text("usb", encoding="utf-8")
    fixed.write_text("fixed", encoding="utf-8")
    store = _store(tmp_path)
    store.upsert(IndexRecord(name=usb.name, path=str(usb), validated_path=True))
    store.upsert(IndexRecord(name=fixed.name, path=str(fixed), validated_path=True))

    from automacoes.file_search import unidades
    from automacoes.unidades import DriveInfo
    monkeypatch.setattr(unidades, "detect_drives", lambda: (
        DriveInfo("E:", "USB", "removable", True),
        DriveInfo("C:", "Windows", "fixed", True),
    ))
    monkeypatch.setattr("automacoes.file_search._drive_for", lambda path: "E:" if "usb" in str(path).casefold() else "C:")

    result = FileSearchEngine(store).search("Primary key.txt", removable_only=True)
    assert [item.path for item in result] == [usb.resolve()]


def test_removable_search_returns_nothing_when_drive_is_disconnected(monkeypatch, tmp_path):
    target = tmp_path / "usb" / "Primary key.txt"
    target.parent.mkdir(parents=True)
    target.write_text("usb", encoding="utf-8")
    store = _store(tmp_path)
    store.upsert(IndexRecord(name=target.name, path=str(target), validated_path=True))
    from automacoes.file_search import unidades
    from automacoes.unidades import DriveInfo
    monkeypatch.setattr(unidades, "detect_drives", lambda: (DriveInfo("E:", "USB", "removable", False),))
    monkeypatch.setattr("automacoes.file_search._drive_for", lambda path: "E:")
    assert FileSearchEngine(store).search("Primary key.txt", removable_only=True) == []
