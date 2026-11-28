import pytest

from automacoes.memory_store import MemoryStore


def test_memory_requires_explicit_authorization_and_is_searchable(tmp_path):
    store = MemoryStore(tmp_path / "memorias.json")
    with pytest.raises(PermissionError):
        store.remember("Prefere Spotify", kind="preference")
    item = store.remember("Prefere Spotify", kind="preference", authorized=True, tags=["música"])
    assert store.search("Spotify")[0]["memory_id"] == item["memory_id"]


def test_memory_can_be_scoped_to_project_and_forgotten(tmp_path):
    store = MemoryStore(tmp_path / "memorias.json")
    item = store.remember("Usar testes com mocks", kind="project", project="Jarvis", authorized=True)
    assert store.list(project="Jarvis")[0]["content"] == "Usar testes com mocks"
    assert store.forget(item["memory_id"]) is True
    assert store.list() == []


def test_duplicate_memory_is_reused_and_existing_memory_can_be_updated(tmp_path):
    store = MemoryStore(tmp_path / "memorias.json")
    first = store.remember("Prefere Spotify", kind="preference", authorized=True)
    duplicate = store.remember("prefere spotify", kind="preference", authorized=True)
    assert duplicate["memory_id"] == first["memory_id"]
    updated = store.update(first["memory_id"], "Prefere YouTube", authorized=True)
    assert updated["content"] == "Prefere YouTube"

