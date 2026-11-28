import json

import pytest

from ia.preferencias import PreferenceStore


def test_preferences_require_explicit_authorization_and_are_separate_from_chat(tmp_path):
    path = tmp_path / "memory" / "preferences.json"
    store = PreferenceStore(path)
    assert store.list() == {}
    assert not path.exists()

    with pytest.raises(PermissionError):
        store.save("music", "Spotify")
    assert not path.exists()

    store.save("Music", "Spotify", authorized=True)
    assert store.get("music") == "Spotify"
    assert store.list() == {"music": "Spotify"}
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["preferences"]["music"]["value"] == "Spotify"


def test_preferences_can_be_changed_and_forgotten(tmp_path):
    store = PreferenceStore(tmp_path / "preferences.json")
    store.save("language", "pt-BR", authorized=True)
    store.save("language", "English", authorized=True)
    assert store.get("language") == "English"
    assert store.forget("language")
    assert store.get("language") is None
    assert not store.forget("language")

    store.save("music", "Jazz", authorized=True)
    assert store.forget()
    assert store.list() == {}


def test_corrupt_preferences_are_not_silently_overwritten(tmp_path):
    path = tmp_path / "preferences.json"
    original = "{broken"
    path.write_text(original, encoding="utf-8")
    store = PreferenceStore(path)

    with pytest.raises(ValueError):
        store.save("music", "Jazz", authorized=True)
    assert path.read_text(encoding="utf-8") == original
