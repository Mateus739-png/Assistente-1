import json

import pytest

from automacoes.conversation_store import ConversationStore


def test_conversation_and_messages_persist_immediately(tmp_path):
    store = ConversationStore(tmp_path / "conversas")
    conversation = store.create()
    message = store.append_message(conversation.conversation_id, "VOCÊ", "Planejar projeto Jarvis")

    recovered = ConversationStore(tmp_path / "conversas").load(conversation.conversation_id)
    assert recovered.messages[0].message_id == message.message_id
    assert recovered.title == "Planejar projeto Jarvis"


def test_duplicate_message_id_is_not_written_twice(tmp_path):
    store = ConversationStore(tmp_path / "conversas")
    conversation = store.create()
    store.append_message(conversation.conversation_id, "user", "Olá", message_id="fixed")
    store.append_message(conversation.conversation_id, "user", "Olá", message_id="fixed")
    assert len(store.load(conversation.conversation_id).messages) == 1


def test_list_is_sorted_and_delete_is_recoverable(tmp_path):
    store = ConversationStore(tmp_path / "conversas")
    first = store.create("Primeira")
    second = store.create("Segunda")
    store.append_message(second.conversation_id, "user", "mais recente")
    assert store.list()[0]["conversation_id"] == second.conversation_id
    store.delete(second.conversation_id)
    assert second.conversation_id not in {item["conversation_id"] for item in store.list()}
    assert store.recover(second.conversation_id).deleted_at is None
    assert first.conversation_id in {item["conversation_id"] for item in store.list()}


def test_context_selection_respects_budget(tmp_path):
    store = ConversationStore(tmp_path / "conversas")
    conversation = store.create()
    store.append_message(conversation.conversation_id, "user", "início importante")
    for index in range(5):
        store.append_message(conversation.conversation_id, "assistant", "x" * 20)
    context = store.select_context(conversation.conversation_id, max_chars=35, max_messages=3)
    assert context[0]["content"] == "início importante"
    assert sum(len(item["content"]) for item in context) <= 35


def test_corrupt_index_uses_backup(tmp_path):
    store = ConversationStore(tmp_path / "conversas")
    conversation = store.create("recuperável")
    store.append_message(conversation.conversation_id, "user", "mensagem")
    store.index_path.write_text("{ inválido", encoding="utf-8")
    assert store.list()[0]["title"] == "recuperável"

