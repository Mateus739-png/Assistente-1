from threading import Lock
from unittest.mock import Mock, patch

from automacoes.file_context import FileSearchContext
from automacoes.file_search import FileSearchResult
from automacoes.intents import Intent, interpret


def test_required_file_and_folder_phrases_keep_name_type_extension_and_scope():
    dotted = interpret("Procura o arquivo mateus henrique de oliveira.docx no meu computador")
    assert dotted.intent == "search_file"
    assert dotted.category == "file"
    assert dotted.entities["name"] == "mateus henrique de oliveira"
    assert dotted.entities["query"] == "mateus henrique de oliveira.docx"
    assert dotted.entities["extension"] == ".docx"
    assert dotted.entities["record_type"] == "file"
    assert dotted.entities["scope"] == "computer"
    assert dotted.entities["removable_only"] is False

    spoken_extension = interpret("Procura o arquivo mateus henrique de oliveira docx no meu computador")
    assert spoken_extension.entities["name"] == dotted.entities["name"]
    assert spoken_extension.entities["filename"] == dotted.entities["filename"]
    assert spoken_extension.entities["extension"] == ".docx"
    assert spoken_extension.entities["scope"] == "computer"

    removable = interpret("Procura o arquivo mateus oliveira PDF no pendrive")
    assert removable.entities["name"] == "mateus oliveira"
    assert removable.entities["extension"] == ".pdf"
    assert removable.entities["record_type"] == "file"
    assert removable.entities["scope"] == "removable"
    assert removable.entities["removable_only"] is True

    folder_search = interpret("Encontre a pasta de trabalhos")
    assert folder_search.intent == "search_folder"
    assert folder_search.entities["query"] == "trabalhos"
    assert folder_search.entities["record_type"] == "folder"

    folder_open = interpret("Abra a pasta 2DS")
    assert folder_open.intent == "open_folder"
    assert folder_open.entities["query"] == "2ds"
    assert folder_open.entities["record_type"] == "folder"
    assert folder_open.canonical_command == "abrir pasta 2ds"

    mobile = interpret("Procure 2DS no meu dispositivo m\u00f3vel")
    assert mobile.intent == "search_file"
    assert mobile.entities["query"] == "2ds"
    assert mobile.entities["scope"] == "removable"
    assert mobile.entities["removable_only"] is True


def test_extensions_and_internal_dots_are_split_without_losing_filename_parts():
    dotted = interpret("Procure o arquivo relatorio.final.docx")
    assert dotted.entities["name"] == "relatorio.final"
    assert dotted.entities["extension"] == ".docx"
    assert dotted.entities["filename"] == "relatorio.final.docx"

    spoken = interpret("Procure o arquivo relatorio.final docx")
    assert spoken.entities["name"] == "relatorio.final"
    assert spoken.entities["extension"] == ".docx"
    assert spoken.entities["filename"] == "relatorio.final.docx"

    explicit = interpret("Procure arquivos com extensao .py")
    assert explicit.intent == "search_file"
    assert explicit.entities["query"] == ""
    assert explicit.entities["extension"] == ".py"
    assert explicit.entities["record_type"] == "file"


def test_drive_scope_and_legacy_intents_remain_compatible():
    drive = interpret("Procure config.json na unidade D")
    assert drive.entities["scope"] == "drive"
    assert drive.entities["drive"] == "D:"
    assert drive.entities["extension"] == ".json"

    assert interpret("Abra o Spotify").intent == "open_app"
    spotify_search = interpret("Pesquise por tesuy funk no Spotify")
    assert spotify_search.intent == "search"
    assert spotify_search.application == "spotify"
    assert spotify_search.entities["query"] == "tesuy funk"


def test_file_normalization_keeps_the_original_text_and_punctuation():
    from automacoes import normalizar_texto

    original = "Procure o arquivo relatorio.final.docx no meu computador"
    intent = interpret(original)
    assert normalizar_texto(original, intent=intent) == original
    assert normalizar_texto(original) == original


def test_file_intent_is_passed_as_structured_data_without_reinterpretation(monkeypatch):
    import automacoes

    intent = interpret("Procura o arquivo Primary key.txt no pendrive")
    execute_local = Mock(return_value="Pesquisa concluida: sem resultados.")
    monkeypatch.setattr(automacoes, "executar_comando_local", execute_local)
    monkeypatch.setattr(automacoes, "interpret", Mock(side_effect=AssertionError("Intent foi reinterpretada")))
    monkeypatch.setattr(automacoes, "confirmacao_pendente", None)

    result = automacoes.executar_comando(intent.canonical_command, intent=intent)

    assert result.startswith("Pesquisa concluida:")
    assert execute_local.call_args.args[0] is intent
    assert execute_local.call_args.kwargs["perfil"] == "privado"


def test_intent_survives_task_storage_and_interface_dispatch():
    from interface import JarvisInterface
    from automacoes.intents import ConversationContext
    from automacoes.task_manager import TaskManager

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.contexto_intencoes = ConversationContext()
    ui.contexto_intencoes_lock = Lock()
    ui.task_manager = TaskManager()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui.adicionar_mensagem = Mock()
    ui.tts_lock = Lock()
    ui.finalizar_tarefa = Mock()
    ui.atualizar_estado = Mock()
    original = interpret("Procure Primary key.txt no meu pendrive")
    ui.contexto_intencoes.resolve = Mock(return_value=original)

    with patch("interface.executar_comando", return_value="Pesquisa concluida: sem resultados.") as execute, patch("interface.falar"):
        ui.processar_texto("Procure Primary key.txt no meu pendrive", "Privado")

    dispatched = execute.call_args.kwargs["intent"]
    assert isinstance(dispatched, Intent)
    assert dispatched is original
    assert dispatched.category == original.category == "file"
    assert dispatched.intent == original.intent == "search_file"
    assert dispatched.entities == original.entities
    assert dispatched.canonical_command == original.canonical_command


def test_composite_search_open_keeps_removable_scope_and_uses_search_context(monkeypatch, tmp_path):
    from automacoes import local_executor
    import automacoes

    target = tmp_path / "Primary key.txt"
    target.write_text("fixture", encoding="utf-8")
    result = FileSearchResult("fixture", target.name, target, "file", "other", ".txt", .99, "exact", drive="E:")
    context = FileSearchContext()
    engine = Mock()
    engine.search.return_value = [result]
    opener = Mock()
    monkeypatch.setattr(local_executor, "FILE_CONTEXT", context)
    monkeypatch.setattr(local_executor, "FileSearchEngine", lambda: engine)
    monkeypatch.setattr(local_executor.os, "startfile", opener, raising=False)
    monkeypatch.setattr(automacoes, "confirmacao_pendente", None)

    parsed = interpret("Procure Primary key.txt no meu pendrive e abra Primary key.txt")
    assert parsed.intent == "sequence"
    assert parsed.actions[0].entities["scope"] == "removable"
    assert parsed.actions[1].entities["scope"] == "removable"
    assert parsed.actions[1].entities["use_previous_search"] is True

    response = automacoes.executar_comando("Procure Primary key.txt no meu pendrive e abra Primary key.txt", intent=parsed)

    assert opener.call_count == 1
    opener.assert_called_once_with(str(target))
    engine.search.assert_called_once()
    assert engine.search.call_args.kwargs["removable_only"] is True
    assert context.session.scope == "removable"
    assert "Abertura solicitada" in response


def test_file_commands_never_fall_through_to_spotify_or_web(monkeypatch):
    import automacoes

    monkeypatch.setattr(automacoes, "confirmacao_pendente", None)
    monkeypatch.setattr(automacoes, "executar_comando_local", Mock(return_value="Busca local"))
    forbidden = Mock(side_effect=AssertionError("intent de arquivo caiu no roteamento web/Spotify"))
    monkeypatch.setattr(automacoes, "pesquisar_spotify", forbidden)
    monkeypatch.setattr(automacoes, "pesquisar_google", forbidden)

    assert automacoes.executar_comando("Procure 2DS no meu dispositivo movel") == "Busca local"
    forbidden.assert_not_called()
