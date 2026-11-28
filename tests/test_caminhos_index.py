from automacoes import caminhos
from automacoes.indice_store import IndexRecord, IndexStore


def test_encontrar_caminho_accepts_environment_path_and_indexed_drive(monkeypatch, tmp_path):
    drive = tmp_path / "D Drive"
    drive.mkdir()
    document = drive / "Projeto Jarvis.txt"
    document.write_text("ok", encoding="utf-8")
    store_path = tmp_path / "indice.json"
    store = IndexStore(store_path)
    store.upsert(IndexRecord(name=document.name, path=str(document), record_type="file", validated_path=True))

    monkeypatch.setenv("JARVIS_DOCUMENT", str(document))
    monkeypatch.setattr(caminhos, "PASTAS_BUSCA", (tmp_path / "empty",))
    monkeypatch.setattr(caminhos, "DEFAULT_INDEX_PATH", store_path)

    assert caminhos.encontrar_caminho("%JARVIS_DOCUMENT%") == [document.resolve()]
    assert caminhos.encontrar_caminho("Projeto Jarvis") == [document.resolve()]
