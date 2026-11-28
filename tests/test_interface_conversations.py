from concurrent.futures import Future
from threading import RLock
from unittest.mock import Mock, patch

from automacoes.conversation_store import ConversationStore


class ImmediateExecutor:
    def submit(self, function, *args, **kwargs):
        future = Future()
        try:
            future.set_result(function(*args, **kwargs))
        except Exception as error:
            future.set_exception(error)
        return future


def _ui(tmp_path):
    from interface import JarvisInterface

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.conversation_store = ConversationStore(tmp_path / "conversas")
    ui.persistence_executor = ImmediateExecutor()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui._conversation_message_lock = RLock()
    ui.conversation_id = None
    ui.conversation_messages = []
    ui._conversation_message_keys = set()
    ui._render_message = Mock()
    from automacoes.memory_intelligence import MemoryIntelligence
    from automacoes.memory_store import MemoryStore
    ui.memory_intelligence = MemoryIntelligence()
    ui.memory_store = MemoryStore(tmp_path / "memorias.json")
    ui.pending_memory_action = None
    return ui


def test_interface_persists_each_message_and_deduplicates_rendering(tmp_path):
    ui = _ui(tmp_path)

    ui.adicionar_mensagem("VOCÊ", "Olá")
    ui.adicionar_mensagem("VOCÊ", "Olá")
    ui.adicionar_mensagem("JARVIS", "Olá, como posso ajudar?")

    conversation = ui.conversation_store.load(ui.conversation_id)
    assert [(item.author, item.content) for item in conversation.messages] == [
        ("user", "Olá"),
        ("assistant", "Olá, como posso ajudar?"),
    ]
    assert ui._render_message.call_count == 2


def test_qwen_context_is_bounded_and_keeps_recent_messages(tmp_path):
    ui = _ui(tmp_path)
    ui.conversation_messages = [
        {"author": "user", "content": "Objetivo inicial"},
        {"author": "assistant", "content": "a" * 6000},
        {"author": "user", "content": "pedido atual"},
    ]

    with patch("interface.perguntar", return_value="ok") as ask:
        assert ui._perguntar_com_contexto("pedido atual") == "ok"

    prompt = ask.call_args.args[0]
    assert len(prompt) < 10000
    assert "Objetivo inicial" in prompt
    assert "pedido atual" in prompt


def test_qwen_context_includes_only_relevant_persistent_memories(tmp_path):
    ui = _ui(tmp_path)
    ui.memory_store.remember("O projeto Jarvis usa Python", kind="project", authorized=True)
    ui.memory_store.remember("A cor favorita é laranja", kind="preference", authorized=True)
    ui.conversation_messages = [{"author": "user", "content": "Como está o projeto Jarvis?"}]

    with patch("interface.perguntar", return_value="ok") as ask:
        ui._perguntar_com_contexto("Como está o projeto Jarvis?")

    prompt = ask.call_args.args[0]
    assert "O projeto Jarvis usa Python" in prompt
    assert "A cor favorita é laranja" not in prompt

