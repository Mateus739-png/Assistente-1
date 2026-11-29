from automacoes.intents import ConversationContext, interpret
from automacoes import normalizar_texto
from automacoes.task_manager import TaskManager, TaskStatus
from threading import Lock
from unittest.mock import Mock, patch
import pytest


OPEN_APP_CORPUS = (
    "Open Spotify.",
    "Open the Spotify app.",
    "Open up Spotify.",
    "Launch Spotify.",
    "Start Spotify.",
    "Run Spotify.",
    "Fire up Spotify.",
    "Bring up Spotify.",
    "Pull up Spotify.",
    "Get Spotify running.",
    "Get Spotify open.",
    "Can you open Spotify?",
    "Could you please open Spotify?",
    "Would you open Spotify?",
    "Would you mind opening Spotify?",
    "I'd like to open Spotify.",
    "I'd love to open Spotify.",
    "I want you to open Spotify.",
    "I need you to open Spotify.",
    "Please open Spotify for me.",
    "Please launch Spotify.",
    "I would like you to launch Spotify.",
    "Start the Spotify app.",
    "Bring up the Spotify app.",
    "Get the Spotify app running.",
    "Could we open Spotify?",
    "Can we launch Spotify?",
    "Launching Spotify.",
    "Open the Spotify app for me.",
    "Open Spotify please.",
    "Abre Spotify.",
    "Abre o Spotify.",
    "Abrir Spotify.",
    "Abra o Spotify.",
    "Inicia Spotify.",
    "Iniciar o Spotify.",
    "Execute Spotify.",
    "Rode Spotify.",
    "Liga o Spotify.",
    "Começa o Spotify.",
    "Quero abrir o Spotify.",
    "Eu queria abrir o Spotify.",
    "Gostaria de abrir Spotify.",
    "Tem como abrir o Spotify?",
    "Dá pra iniciar o Spotify.",
    "Pode abrir o Spotify.",
    "Abre aí o Spotify.",
    "Me abre Spotify.",
    "Abre o aplicativo Spotify.",
    "Você consegue abrir Spotify?",
)


MUSIC_CONTROL_CORPUS = (
    ("pause music", "pause_music"),
    ("pause the music", "pause_music"),
    ("pause Spotify", "pause_music"),
    ("hold the music", "pause_music"),
    ("stop playback", "pause_music"),
    ("put the music on pause", "pause_music"),
    ("pause the song", "pause_music"),
    ("suspend music", "pause_music"),
    ("pausa música", "pause_music"),
    ("pausar a música", "pause_music"),
    ("pare a música", "pause_music"),
    ("parar reprodução", "pause_music"),
    ("interrompe a faixa", "pause_music"),
    ("segura a música", "pause_music"),
    ("coloca música em pausa", "pause_music"),
    ("resume music", "resume_music"),
    ("resume playback", "resume_music"),
    ("continue music", "resume_music"),
    ("unpause Spotify", "resume_music"),
    ("start playing music", "resume_music"),
    ("play music", "resume_music"),
    ("pick up where it left off", "resume_music"),
    ("keep the music going", "resume_music"),
    ("retoma música", "resume_music"),
    ("continuar a música", "resume_music"),
    ("continua de onde parou", "resume_music"),
    ("despausa Spotify", "resume_music"),
    ("skip this song", "next_track"),
    ("skip this track", "next_track"),
    ("next song", "next_track"),
    ("next track", "next_track"),
    ("move on to the next song", "next_track"),
    ("play the next track", "next_track"),
    ("skip this one", "next_track"),
    ("advance to the next track", "next_track"),
    ("pula essa faixa", "next_track"),
    ("pular para próxima música", "next_track"),
    ("próxima música", "next_track"),
    ("passa para próxima música", "next_track"),
    ("avança a faixa", "next_track"),
    ("previous song", "previous_track"),
    ("go back to the previous track", "previous_track"),
    ("replay the last song", "previous_track"),
    ("play the previous song", "previous_track"),
    ("go back one track", "previous_track"),
    ("volta para música anterior", "previous_track"),
    ("música anterior", "previous_track"),
    ("voltar faixa anterior", "previous_track"),
    ("mute Spotify", "mute_music"),
    ("mute the music", "mute_music"),
    ("silence the music", "mute_music"),
    ("unmute Spotify", "unmute_music"),
    ("unmute the music", "unmute_music"),
    ("desmutar Spotify", "unmute_music"),
)


def test_open_app_regression_corpus_has_at_least_30_paraphrases():
    assert len(OPEN_APP_CORPUS) >= 30
    for phrase in OPEN_APP_CORPUS:
        result = interpret(phrase)
        assert result.intent == "open_app", phrase
        assert result.application == "spotify", phrase
        assert result.canonical_command == "abrir spotify", phrase


def test_abro_is_a_natural_open_variation_for_known_apps():
    for phrase, application in (
        ("Abro Spotify", "spotify"),
        ("Abro o Spotify", "spotify"),
        ("Abra o Spotify", "spotify"),
        ("Abrir Spotify", "spotify"),
        ("Abro o navegador", "browser"),
    ):
        result = interpret(phrase)
        assert result.intent == "open_app", phrase
        assert result.application == application, phrase


def test_abro_em_frase_nao_direta_nao_abre_aplicativo():
    for phrase in (
        "Eu abro o Spotify quando estudo.",
        "Não abro o Spotify agora.",
        "Talvez eu abro o navegador depois.",
    ):
        result = interpret(phrase)
        assert result.intent != "open_app", phrase


def test_music_control_regression_corpus_has_at_least_30_paraphrases():
    assert len(MUSIC_CONTROL_CORPUS) >= 30
    for phrase, expected_intent in MUSIC_CONTROL_CORPUS:
        result = interpret(phrase)
        assert result.intent == expected_intent, (phrase, result.to_dict())
        assert result.application == "spotify", phrase
        assert result.is_action
        assert not result.requires_clarification


def test_spotify_paraphrases_pt_en_and_mixed_language():
    for phrase in (
        "Abre o Spotify.",
        "Open Spotify.",
        "Can you open Spotify?",
    ):
        result = interpret(phrase)
        assert result.intent == "open_app"
        assert result.application == "spotify"
        assert result.canonical_command == "abrir spotify"

    result = interpret("Abre Spotify and play Numb")
    assert result.intent == "sequence"
    assert [item.canonical_command for item in result.actions] == [
        "abrir spotify",
        "toque Numb no spotify",
    ]


def test_generic_music_requests_ask_for_missing_details():
    for phrase in (
        "Quero ouvir música",
        "Coloca alguma coisa para tocar",
        "Play something",
        "Can you put some music on?",
    ):
        result = interpret(phrase)
        assert result.is_action
        assert result.requires_clarification


def test_track_and_artist_are_preserved_for_supported_platforms():
    result = interpret("Play Numb by Linkin Park on Spotify")
    assert result.intent == "play_song"
    assert result.application == "spotify"
    assert result.entities["query"] == "Numb by Linkin Park"
    assert result.canonical_command == "toque Numb by Linkin Park no spotify"


def test_questions_hypotheticals_and_negation_do_not_become_actions():
    for phrase, expected in (
        ("Is Spotify open?", "question"),
        ("Estou pensando em abrir o Spotify", "hypothetical"),
        ("Não abra o Spotify", "negated_action"),
    ):
        result = interpret(phrase)
        assert result.intent == expected
        assert not result.is_action


def test_interface_distinguishes_valid_empty_local_results_from_executor_failures():
    from interface import JarvisInterface
    assert not JarvisInterface._resultado_indica_falha("Pesquisa concluída: NÃ£o encontrei resultados.")
    assert not JarvisInterface._resultado_indica_falha("Consulta de unidades concluída: nenhuma unidade disponível.")


def test_composite_sequence_preserves_order_and_rejects_uncertain_step():
    result = interpret("Open Chrome, open Spotify and play Numb")
    assert result.intent == "sequence"
    assert [step.application for step in result.actions] == ["chrome", "spotify", "spotify"]
    assert not result.requires_clarification

    uncertain = interpret("Open Chrome and play something")
    assert uncertain.intent == "sequence"
    assert uncertain.requires_clarification


def test_context_repeat_correction_and_ambiguity():
    context = ConversationContext()
    assert context.resolve("Faz novamente").requires_clarification

    last = interpret("Play Numb on Spotify")
    context.remember(last)
    repeated = context.resolve("Do that again")
    assert repeated.canonical_command == last.canonical_command
    assert repeated.reason == "context_repeat"

    corrected = context.resolve("Eu quis dizer Spotify")
    assert corrected.canonical_command == last.canonical_command
    assert corrected.reason == "platform_correction"
    assert context.resolve("Abre ele").requires_clarification
    assert context.resolve("Não era isso").requires_clarification


def test_real_case_open_spotify_without_starting_playback():
    for phrase in (
        "Abre o Spotify, mas não toca nada.",
        "Open Spotify, but don't play anything.",
    ):
        result = interpret(phrase)
        assert result.intent == "open_app"
        assert result.canonical_command == "abrir spotify"
        assert result.entities["playback"] is False


def test_real_case_open_spotify_and_play_named_track_is_preserved():
    result = interpret("Abre o Spotify e toca Tsuy Funk.")
    assert result.intent == "sequence"
    assert not result.requires_clarification
    assert [step.canonical_command for step in result.actions] == [
        "abrir spotify",
        "toque Tsuy Funk no spotify",
    ]


def test_bare_spotify_asks_without_context_and_fills_pending_platform():
    context = ConversationContext()
    assert context.resolve("Spotify.").reason == "app_mention_no_action"

    pending_track = interpret("Play Numb")
    context.ask(pending_track)
    resolved = context.resolve("Spotify.")
    assert resolved.intent == "play_song"
    assert resolved.application == "spotify"
    assert resolved.canonical_command == "toque Numb no spotify"


def test_next_and_stop_require_recent_music_context():
    context = ConversationContext()
    assert context.resolve("A próxima.").reason == "no_music_context"
    assert context.resolve("Pode parar.").requires_clarification

    context.remember(interpret("Play Tsuy Funk on Spotify"))
    assert context.resolve("A próxima.").intent == "next_track"
    assert context.resolve("Pode parar.").intent == "pause_music"


def test_open_spotify_then_generic_song_opens_before_asking_for_choice():
    result = interpret("Abre o Spotify e toca uma música.")
    assert result.intent == "sequence"
    assert result.requires_clarification
    assert result.actions[0].canonical_command == "abrir spotify"
    assert not result.actions[0].requires_clarification
    assert result.actions[1].requires_clarification
    assert result.actions[1].reason == "missing_track"
    assert result.actions[1].application == "spotify"

    context = ConversationContext()
    context.remember(result.actions[0])
    context.ask(result.actions[1])
    track = context.resolve("Tsuy Funk")
    assert track.intent == "play_song"
    assert track.canonical_command == "toque Tsuy Funk no spotify"


def test_interface_executes_clear_prefix_with_mocked_effects_then_clarifies():
    from interface import JarvisInterface

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.contexto_intencoes = ConversationContext()
    ui.contexto_intencoes_lock = Lock()
    ui.task_manager = TaskManager()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui.adicionar_mensagem = Mock()
    ui.tts_lock = Lock()
    ui.finalizar_tarefa = Mock()
    ui.atualizar_estado = Mock()

    with patch("interface.executar_comando", side_effect=["Spotify aberto", "Faixa tocando"]) as execute, patch("interface.falar"):
        ui.processar_texto("Abre o Spotify e toca uma música.", "Privado")
        ui.processar_texto("Tsuy Funk", "Privado")

    assert [call.args for call in execute.call_args_list] == [
        ("abrir spotify",),
        ("toque Tsuy Funk no spotify",),
    ]
    assert "Qual música" in ui.adicionar_mensagem.call_args_list[0].args[1]
    assert len(ui.task_manager.history()) == 1
    task = ui.task_manager.history()[0]
    assert task.status == TaskStatus.COMPLETED
    assert task.steps[0].attempts == 1


def test_interface_does_not_dispatch_a_preference_statement():
    from interface import JarvisInterface

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.contexto_intencoes = ConversationContext()
    ui.contexto_intencoes_lock = Lock()
    ui.task_manager = TaskManager()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui.adicionar_mensagem = Mock()
    ui.finalizar_tarefa = Mock()

    with patch("interface.executar_comando") as execute, patch("interface.perguntar") as ask_model:
        ui.processar_texto("Eu gosto de ouvir música no Spotify.", "Privado")

    execute.assert_not_called()
    ask_model.assert_not_called()
    assert "preferência" in ui.adicionar_mensagem.call_args.args[1]


def test_interface_uses_recent_playback_context_for_next_and_stop():
    from interface import JarvisInterface

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.contexto_intencoes = ConversationContext()
    ui.contexto_intencoes_lock = Lock()
    ui.task_manager = TaskManager()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui.adicionar_mensagem = Mock()
    ui.tts_lock = Lock()
    ui.finalizar_tarefa = Mock()
    ui.atualizar_estado = Mock()

    with patch("interface.executar_comando", side_effect=["Spotify aberto", "Faixa tocando", "Faixa avançada", "Reprodução pausada"]) as execute, patch("interface.falar"):
        ui.processar_texto("Abre Spotify e toca Tsuy Funk", "Privado")
        ui.processar_texto("A próxima", "Privado")
        ui.processar_texto("Pode parar", "Privado")

    assert [call.args for call in execute.call_args_list] == [
        ("abrir spotify",),
        ("toque Tsuy Funk no spotify",),
        ("proxima musica",),
        ("pausar musica",),
    ]


def test_public_profile_can_open_spotify_with_mocked_launcher(monkeypatch):
    import automacoes.perfil_publico as public_profile
    from automacoes import app_manager

    launcher = Mock(return_value="Spotify aberto")
    monkeypatch.setattr(app_manager, "abrir_aplicativo", launcher)
    assert public_profile.executar_comando_publico("abrir Spotify") == "Spotify aberto"
    launcher.assert_called_once_with("spotify")


def test_correction_resumes_pending_step_without_reopening_completed_app():
    from interface import JarvisInterface

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.contexto_intencoes = ConversationContext()
    ui.contexto_intencoes_lock = Lock()
    ui.task_manager = TaskManager()
    ui.preference_store = Mock()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui.adicionar_mensagem = Mock()
    ui.tts_lock = Lock()
    ui.finalizar_tarefa = Mock()
    ui.atualizar_estado = Mock()

    with patch("interface.executar_comando", side_effect=["Spotify aberto", "Faixa tocando"]) as execute, patch("interface.falar"):
        ui.processar_texto("Abre o Spotify e toca uma música", "Privado")
        ui.processar_texto("Não, a outra.", "Privado")
        ui.processar_texto("Tsuy Funk", "Privado")

    assert [call.args for call in execute.call_args_list] == [
        ("abrir spotify",),
        ("toque Tsuy Funk no spotify",),
    ]
    task = ui.task_manager.history()[0]
    assert task.status == TaskStatus.COMPLETED
    assert len(task.corrections) >= 1
    assert task.steps[0].attempts == 1


def test_failed_task_recovers_only_incomplete_step_after_explicit_continue():
    from interface import JarvisInterface

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.contexto_intencoes = ConversationContext()
    ui.contexto_intencoes_lock = Lock()
    ui.task_manager = TaskManager()
    ui.preference_store = Mock()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui.adicionar_mensagem = Mock()
    ui.tts_lock = Lock()
    ui.finalizar_tarefa = Mock()
    ui.atualizar_estado = Mock()

    with patch("interface.executar_comando", side_effect=[RuntimeError("temporarily unavailable"), "Spotify aberto"]) as execute, patch("interface.falar"):
        ui.processar_texto("Open Spotify", "Privado")
        task = ui.task_manager.history()[0]
        assert task.status == TaskStatus.FAILED
        ui.processar_texto("Continua de onde parou", "Privado")

    assert execute.call_count == 2
    recovered = ui.task_manager.history()[0]
    assert recovered.status == TaskStatus.COMPLETED
    assert recovered.steps[0].attempts == 2


def test_cancel_part_keeps_completed_prefix_and_does_not_execute_pending_step():
    from interface import JarvisInterface

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.contexto_intencoes = ConversationContext()
    ui.contexto_intencoes_lock = Lock()
    ui.task_manager = TaskManager()
    ui.preference_store = Mock()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui.adicionar_mensagem = Mock()
    ui.tts_lock = Lock()
    ui.finalizar_tarefa = Mock()

    with patch("interface.executar_comando", return_value="Spotify aberto") as execute, patch("interface.falar"):
        ui.processar_texto("Abre Spotify e toca uma música", "Privado")
        task_id = ui.contexto_intencoes.active_task_id
        ui.processar_texto("Cancela essa parte", "Privado")

    execute.assert_called_once_with("abrir spotify")
    task = ui.task_manager.get(task_id)
    assert task.status == TaskStatus.CANCELLED
    assert task.steps[0].status.value == "completed"
    assert task.steps[1].status.value == "cancelled"


def test_music_preference_is_a_statement_not_a_play_request():
    result = interpret("Eu gosto de ouvir música no Spotify.")
    assert result.intent == "statement"
    assert result.reason == "preference_or_habit"
    assert not result.is_action

    for phrase in ("Eu costumo ouvir música no Spotify.", "Seria legal abrir o Spotify.", "Estou pensando em abrir o Spotify."):
        intent = interpret(phrase)
        assert not intent.is_action, (phrase, intent.to_dict())


def test_context_expiry_clears_references_pending_and_music_state():
    now = [100.0]
    context = ConversationContext(ttl_seconds=10, clock=lambda: now[0])
    context.set_active_task("task-live")
    context.remember(interpret("Play Tsuy Funk on Spotify"))
    assert context.references
    now[0] += 11

    assert context.expire_if_stale()
    assert context.expired_task_id == "task-live"
    assert context.active_task_id is None
    assert context.references == []
    assert context.recent == []
    assert not context.music_active
    assert context.resolve("A próxima").requires_clarification


def test_corrections_are_recorded_without_replaying_completed_action():
    context = ConversationContext()
    context.remember(interpret("Open Spotify"))
    correction = context.resolve("Não, a outra.")
    assert correction.intent == "correction"
    assert correction.requires_clarification
    assert context.corrections == ["Não, a outra."]


def test_existing_english_aliases_and_new_paraphrases_normalize_to_legacy_commands():
    assert normalizar_texto("open spotify") == "abrir spotify"
    assert normalizar_texto("open the file explorer") == "abrir explorer"
    assert normalizar_texto("listen to music on Spotify") == "toque music no spotify"


def test_bad_input_and_nonsense_are_safe_unknowns():
    assert interpret(None).intent == "unknown"
    result = interpret("blue triangle quietly")
    assert result.intent == "unknown"
    assert not result.is_action


def test_preference_requests_are_explicit_and_separate_from_personal_statements():
    save = interpret("Lembre que eu prefiro Spotify para música.")
    assert save.intent == "save_preference"
    assert save.entities == {"operation": "save", "key": "music", "value": "spotify"}

    change = interpret("Mude minha preferência de idioma para English.")
    assert change.intent == "save_preference"
    assert change.entities["value"] == "english"

    assert interpret("Qual é minha preferência de música?").intent == "get_preference"
    assert interpret("Esqueça minha preferência de música.").intent == "forget_preference"
    assert interpret("Liste minhas preferências.").intent == "list_preferences"
    assert interpret("Eu gosto de ouvir música no Spotify.").intent == "statement"


def test_preference_intent_uses_store_only_after_explicit_user_request():
    from interface import JarvisInterface

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.contexto_intencoes = ConversationContext()
    ui.contexto_intencoes_lock = Lock()
    ui.task_manager = TaskManager()
    ui.preference_store = Mock()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui.adicionar_mensagem = Mock()
    ui.tts_lock = Lock()
    ui.finalizar_tarefa = Mock()

    with patch("interface.falar"):
        ui.processar_texto("Lembre que eu prefiro Spotify para música.", "Privado")
        ui.processar_texto("Eu gosto de ouvir música no Spotify.", "Privado")

    ui.preference_store.save.assert_called_once_with("music", "spotify", authorized=True)


def test_public_profile_cannot_read_or_write_private_preferences():
    from interface import JarvisInterface

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.contexto_intencoes = ConversationContext()
    ui.contexto_intencoes_lock = Lock()
    ui.task_manager = TaskManager()
    ui.preference_store = Mock()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui.adicionar_mensagem = Mock()
    ui.finalizar_tarefa = Mock()

    ui.processar_texto("Qual é minha preferência de música?", "Público")

    ui.preference_store.get.assert_not_called()
    ui.preference_store.save.assert_not_called()
    assert "perfil privado" in ui.adicionar_mensagem.call_args.args[1]


@pytest.mark.parametrize(
    ("phrase", "expected_intent", "expected_value"),
    [
        ("Aumenta o volume.", "adjust_volume", 10),
        ("Diminui o volume.", "adjust_volume", -10),
        ("Aumenta o volume para 40.", "set_volume", 40),
        ("Coloca o volume em 70%.", "set_volume", 70),
        ("Deixa no volume máximo.", "set_volume", 100),
        ("Coloca no mínimo.", "set_volume", 0),
        ("Aumenta 10 pontos.", "adjust_volume", 10),
        ("Diminui 20 pontos.", "adjust_volume", -20),
    ],
)
def test_volume_commands_are_structured_without_ai(phrase, expected_intent, expected_value):
    result = interpret(phrase)
    key = "delta" if expected_intent == "adjust_volume" else "value"
    assert result.intent == expected_intent
    assert result.category == "volume"
    assert result.entities[key] == expected_value
    assert not result.requires_clarification


def test_volume_mute_query_range_and_compound_sequence():
    assert interpret("Silencia o computador").intent == "mute_volume"
    assert interpret("Tira do mudo").intent == "unmute_volume"
    assert interpret("Qual é o volume atual?").intent == "get_volume"
    outside = interpret("Coloca o volume em 150%")
    assert outside.requires_clarification
    assert outside.reason == "volume_out_of_range"

    sequence = interpret("Coloca o volume em 35 e depois aumenta 5")
    assert sequence.intent == "sequence"
    assert [step.intent for step in sequence.actions] == ["set_volume", "adjust_volume"]
    assert [step.entities for step in sequence.actions] == [{"value": 35}, {"delta": 5}]


@pytest.mark.parametrize(
    ("phrase", "expected_intent", "expected_app"),
    [
        ("Abre o Firefox", "open_app", "firefox"),
        ("Fecha o Spotify", "close_window", "spotify"),
        ("Encerra o Chrome", "terminate_app", "chrome"),
        ("Fecha todas as janelas do navegador", "close_browser_windows", "browser"),
        ("Minimiza o Discord", "minimize_app", "discord"),
        ("Maximiza o Spotify", "maximize_app", "spotify"),
        ("Alterna para o Steam", "focus_app", "steam"),
        ("Traz o Chrome para frente", "focus_app", "chrome"),
        ("Fecha somente a janela atual", "close_current_window", None),
    ],
)
def test_application_lifecycle_commands_are_structured(phrase, expected_intent, expected_app):
    result = interpret(phrase)
    assert result.intent == expected_intent
    assert result.application == expected_app
    assert result.is_action


def test_reopen_app_uses_only_recent_application_context():
    context = ConversationContext()
    assert context.resolve("Abre novamente o aplicativo").requires_clarification
    context.remember(interpret("Open Firefox"))
    reopened = context.resolve("Abre novamente o aplicativo")
    assert reopened.intent == "open_app"
    assert reopened.application == "firefox"


def test_executor_error_strings_are_recorded_as_task_failures():
    from interface import JarvisInterface

    assert JarvisInterface._resultado_indica_falha("Erro ao abrir o Spotify.")
    assert JarvisInterface._resultado_indica_falha("Failed to start application")
    assert not JarvisInterface._resultado_indica_falha("Abrindo o Spotify.")


def test_sensitive_action_waits_for_confirmation_and_runs_only_after_yes():
    from interface import JarvisInterface

    assert interpret("Desligar computador").canonical_command == "desligar computador"
    ui = JarvisInterface.__new__(JarvisInterface)
    ui.contexto_intencoes = ConversationContext()
    ui.contexto_intencoes_lock = Lock()
    ui.task_manager = TaskManager()
    ui.preference_store = Mock()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui.adicionar_mensagem = Mock()
    ui.tts_lock = Lock()
    ui.finalizar_tarefa = Mock()
    ui.atualizar_estado = Mock()

    prompt = "Confirma que quer desligar o computador? Responda sim ou não."
    with patch("interface.executar_comando", side_effect=[prompt, "Computador desligando."]) as execute, patch("interface.falar"):
        ui.processar_texto("Desligar computador", "Privado")
        task = ui.task_manager.history()[0]
        assert task.status == TaskStatus.WAITING_INFO
        assert task.steps[0].awaiting_confirmation
        ui.processar_texto("Sim", "Privado")

    assert [call.args for call in execute.call_args_list] == [
        ("desligar computador",),
        ("sim",),
    ]
    assert ui.task_manager.history()[0].status == TaskStatus.COMPLETED


def test_sensitive_action_is_cancelled_on_no_and_ambiguous_answer_does_not_execute():
    from interface import JarvisInterface

    ui = JarvisInterface.__new__(JarvisInterface)
    ui.contexto_intencoes = ConversationContext()
    ui.contexto_intencoes_lock = Lock()
    ui.task_manager = TaskManager()
    ui.preference_store = Mock()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui.adicionar_mensagem = Mock()
    ui.tts_lock = Lock()
    ui.finalizar_tarefa = Mock()

    prompt = "Confirma que quer desligar o computador? Responda sim ou não."
    with patch("interface.executar_comando", side_effect=[prompt, prompt, "Ação cancelada."]) as execute, patch("interface.falar"):
        ui.processar_texto("Restart computer", "Privado")
        ui.processar_texto("Abre Spotify", "Privado")
        assert execute.call_count == 1
        ui.processar_texto("Não", "Privado")

    assert execute.call_count == 2
    task = ui.task_manager.history()[0]
    assert task.status == TaskStatus.CANCELLED
    assert task.steps[0].status.value == "cancelled"


def test_legacy_confirmation_decline_clears_pending_without_invoking_action(monkeypatch):
    import automacoes

    action = Mock()
    monkeypatch.setattr(automacoes, "confirmacao_pendente", action)
    response = automacoes.executar_comando("Não")

    action.assert_not_called()
    assert automacoes.confirmacao_pendente is None
    assert "cancelada" in response.casefold()


def test_interface_expires_old_waiting_task_before_resolving_new_reference():
    from interface import JarvisInterface

    now = [10.0]
    ui = JarvisInterface.__new__(JarvisInterface)
    ui.contexto_intencoes = ConversationContext(ttl_seconds=5, clock=lambda: now[0])
    ui.contexto_intencoes_lock = Lock()
    ui.task_manager = TaskManager(clock=lambda: now[0])
    ui.preference_store = Mock()
    ui.root = type("Root", (), {"after": staticmethod(lambda delay, callback: callback())})()
    ui.adicionar_mensagem = Mock()
    ui.finalizar_tarefa = Mock()

    old, _ = ui.task_manager.create("Play a song")
    waiting = {"intent": "play_song", "category": "music", "is_action": True, "requires_clarification": True}
    ui.task_manager.interpret(old.task_id, {"intent": "play_song"}, [waiting])
    ui.task_manager.wait_for_info(old.task_id, "Qual música?", 0)
    ui.contexto_intencoes.set_active_task(old.task_id)
    now[0] += 6

    ui.processar_texto("Spotify.", "Privado")

    assert ui.task_manager.get(old.task_id).status == TaskStatus.CANCELLED
    assert ui.adicionar_mensagem.call_args.args[1] == "O que você quer fazer no Spotify: abrir, tocar ou pesquisar?"
