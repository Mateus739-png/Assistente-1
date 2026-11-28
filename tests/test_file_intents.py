from automacoes.intents import interpret


def test_file_intents_are_structured_without_changing_app_intents():
    assert interpret("Liste as unidades conectadas").intent == "list_drives"
    assert interpret("Quais pendrives estão conectados").intent == "list_removable_drives"
    result = interpret("Procure primary keys.txt")
    assert result.intent == "search_file"
    assert result.entities["query"] == "primary keys.txt"
    assert interpret("Encontre a pasta Projetos").intent == "search_folder"
    assert interpret("Abra o primeiro resultado").intent == "open_file"
    assert interpret("Mostre onde está esse arquivo").intent == "locate_file"
    assert interpret("Não abra ainda, só mostre o caminho").intent == "locate_file"
    assert interpret("Open Spotify").intent == "open_app"


def test_file_cancellation_and_extension_filters():
    assert interpret("Não abra").intent == "cancel_file"
    result = interpret("Pesquise arquivos com extensão .py")
    assert result.intent == "search_file"
    assert result.entities["extension"] == ".py"


def test_removable_file_scopes_are_structured_and_preserve_query():
    first = interpret("Procure no meu pendrive e abra o Primary key.txt")
    assert [item.intent for item in first.actions] == ["search_file", "open_file"]
    assert first.actions[0].entities["query"] == "primary key.txt"
    assert first.actions[0].entities["removable_only"] is True
    assert first.actions[1].entities["use_previous_search"] is True

    for phrase in ("Pesquise Primary key.txt no pendrive", "Procure no USB e abra Primary key.txt"):
        result = interpret(phrase)
        action = result.actions[0] if result.intent == "sequence" else result
        assert action.entities["query"] == "primary key.txt"
        assert action.entities["removable_only"] is True

    no_open = interpret("Encontre esse arquivo no pendrive, mas não abra")
    assert no_open.intent == "search_file"
    assert no_open.entities["removable_only"] is True
    assert no_open.entities["open_after_search"] is False


def test_specific_drive_scope_is_preserved_in_entities_and_command():
    result = interpret("Procure config.json na unidade E:")
    assert result.entities["drive"] == "E:"
    assert result.entities["removable_only"] is False
    assert "unidade E:" in result.canonical_command

def test_drive_commands_do_not_become_application_or_web_search():
    assert interpret("Abra o meu pendrive").intent == "open_folder"
    sequence = interpret("Abra o meu pendrive e pesquise por 2 ds")
    assert [step.intent for step in sequence.actions] == ["open_folder", "search_file"]
    assert sequence.actions[1].entities["removable_only"] is True

    all_removable = interpret("Procure o arquivo primay keys.txt em todas as unidades removiveis e informe o caminho completo encontrado")
    assert all_removable.intent == "search_file"
    assert all_removable.entities["removable_only"] is True
    assert "primay keys.txt" in all_removable.entities["query"]


def test_natural_drive_and_context_phrases_remain_local_file_intents():
    assert interpret("Identifique minhas unidades removíveis conectadas").intent == "list_removable_drives"
    assert interpret("Liste meus pendrives").intent == "list_removable_drives"
    assert interpret("Procure arquivos no meu USB").entities["removable_only"] is True
    assert interpret("Pesquise em todas as unidades removíveis").entities["removable_only"] is True

    no_open = interpret("Procure um arquivo de teste no meu pendrive, sem abrir")
    assert no_open.intent == "search_file"
    assert no_open.entities["open_after_search"] is False

    assert interpret("Mostre o caminho completo encontrado").entities["reference"] == "ultimo"
    assert interpret("Abra o arquivo encontrado").entities["reference"] == "ultimo"
    assert interpret("Abra o último resultado").entities["reference"] == "ultimo"


def test_file_and_context_compounds_are_split_without_web_or_media_routing():
    result = interpret("Pesquise um arquivo e mostre o caminho")
    assert result.intent == "sequence"
    assert [step.intent for step in result.actions] == ["search_file", "locate_file"]
    assert interpret("Abra o Spotify e pesquise uma música").intent == "sequence"


def test_spotify_search_drops_portuguese_for_marker_without_affecting_platform():
    result = interpret("Pesquise por tesuy funk no Spotify")
    assert result.intent == "search"
    assert result.application == "spotify"
    assert result.entities["query"] == "tesuy funk"
