import pytest

from automacoes.task_manager import StepStatus, TaskManager, TaskStatus


def _intent(name, command, *, clarification=False):
    return {
        "intent": name,
        "category": "application" if name == "open_app" else "music",
        "is_action": True,
        "requires_clarification": clarification,
        "canonical_command": command,
    }


def test_task_lifecycle_records_received_interpreted_running_and_completed():
    manager = TaskManager()
    task, created = manager.create("Open Spotify and play Tsuy Funk")
    assert created
    assert task.status == TaskStatus.RECEIVED

    task = manager.interpret(task.task_id, {"intent": "sequence"}, [
        _intent("open_app", "abrir spotify"),
        _intent("play_song", "toque Tsuy Funk no spotify"),
    ])
    assert task.status == TaskStatus.INTERPRETED
    assert manager.start_step(task.task_id, 0)
    task = manager.complete_step(task.task_id, 0, "Spotify aberto")
    assert task.steps[0].status == StepStatus.COMPLETED
    assert task.status == TaskStatus.RUNNING

    assert manager.start_step(task.task_id, 1)
    task = manager.complete_step(task.task_id, 1, "Faixa tocando")
    assert task.status == TaskStatus.COMPLETED
    assert task.result == ["Spotify aberto", "Faixa tocando"]


def test_deduplication_blocks_duplicate_in_flight_but_allows_new_completed_request():
    time_now = [100.0]
    manager = TaskManager(clock=lambda: time_now[0], dedupe_seconds=10)
    task, created = manager.create("Abrir Spotify")
    assert created
    duplicate, created = manager.create("  ABRIR   SPOTIFY ")
    assert not created
    assert duplicate.task_id == task.task_id

    manager.interpret(task.task_id, {"intent": "open_app"}, [_intent("open_app", "abrir spotify")])
    manager.start_step(task.task_id, 0)
    manager.complete_step(task.task_id, 0, "ok")
    again, created = manager.create("Abrir Spotify")
    assert created
    assert again.task_id != task.task_id


def test_pending_answer_updates_only_pending_step_and_keeps_finished_step():
    manager = TaskManager()
    task, _ = manager.create("Open Spotify and play a song")
    task = manager.interpret(task.task_id, {"intent": "sequence"}, [
        _intent("open_app", "abrir spotify"),
        _intent("play_music", None, clarification=True),
    ])
    manager.start_step(task.task_id, 0)
    manager.complete_step(task.task_id, 0, "Spotify aberto")
    manager.wait_for_info(task.task_id, "Qual música?", step_index=1)
    task = manager.record_correction(task.task_id, "Não, a outra.")
    assert task.steps[0].status == StepStatus.COMPLETED
    assert task.steps[1].status == StepStatus.WAITING_INFO

    task, resumed_step = manager.fulfill_pending(task.task_id, "Tsuy Funk", _intent("play_song", "toque Tsuy Funk no spotify"))
    assert resumed_step == 1
    assert task.status == TaskStatus.INTERPRETED
    assert task.steps[0].status == StepStatus.COMPLETED
    assert task.steps[1].status == StepStatus.PENDING
    assert not manager.start_step(task.task_id, 0)
    assert manager.start_step(task.task_id, 1)
    task = manager.complete_step(task.task_id, 1, "tocando")
    assert task.status == TaskStatus.COMPLETED
    assert task.steps[0].attempts == 1
    assert [item["kind"] for item in task.corrections] == ["correction", "clarification"]


def test_waiting_task_remains_deduplicated_until_context_expires_or_is_resolved():
    now = [0.0]
    manager = TaskManager(clock=lambda: now[0], dedupe_seconds=2)
    task, _ = manager.create("Open Spotify and play a song")
    manager.interpret(task.task_id, {"intent": "sequence"}, [
        _intent("open_app", "abrir spotify"),
        _intent("play_music", None, clarification=True),
    ])
    manager.wait_for_info(task.task_id, "Qual música?", 1)

    now[0] += 600
    duplicate, created = manager.create("Open Spotify and play a song")
    assert not created
    assert duplicate.task_id == task.task_id


def test_cancellation_preserves_completed_steps_and_cancels_pending_work():
    manager = TaskManager()
    task, _ = manager.create("Open Spotify and play a song")
    manager.interpret(task.task_id, {"intent": "sequence"}, [
        _intent("open_app", "abrir spotify"),
        _intent("play_music", None, clarification=True),
    ])
    manager.start_step(task.task_id, 0)
    manager.complete_step(task.task_id, 0, "aberto")
    manager.wait_for_info(task.task_id, "Qual música?", step_index=1)

    task = manager.cancel(task.task_id, "user cancelled", step_index=1)
    assert task.status == TaskStatus.CANCELLED
    assert task.steps[0].status == StepStatus.COMPLETED
    assert task.steps[1].status == StepStatus.CANCELLED
    assert not manager.start_step(task.task_id, 1)


def test_failure_recovery_returns_only_unfinished_step_and_never_runs_it_automatically():
    manager = TaskManager()
    task, _ = manager.create("Open Spotify and play a song")
    manager.interpret(task.task_id, {"intent": "sequence"}, [
        _intent("open_app", "abrir spotify"),
        _intent("play_song", "toque Tsuy Funk no spotify"),
    ])
    manager.start_step(task.task_id, 0)
    manager.complete_step(task.task_id, 0, "aberto")
    manager.start_step(task.task_id, 1)
    task = manager.fail_step(task.task_id, 1, "Spotify indisponível")
    assert task.status == TaskStatus.FAILED
    assert not manager.start_step(task.task_id, 1)

    pending = manager.recover(task.task_id)
    assert pending == [1]
    recovered = manager.get(task.task_id)
    assert recovered.status == TaskStatus.INTERPRETED
    assert recovered.steps[0].attempts == 1
    assert recovered.steps[0].status == StepStatus.COMPLETED
    assert recovered.steps[1].status == StepStatus.PENDING
    assert recovered.steps[1].attempts == 1


def test_task_history_is_session_local_and_returns_copies():
    manager = TaskManager()
    task, _ = manager.create("pergunta")
    task.original_text = "alterado fora do gerenciador"
    assert manager.get(task.task_id).original_text == "pergunta"
    assert len(manager.history()) == 1


def test_task_manager_rejects_invalid_transitions():
    manager = TaskManager()
    task, _ = manager.create("request")
    manager.interpret(task.task_id, {"intent": "open_app"}, [_intent("open_app", "abrir spotify")])
    with pytest.raises(ValueError):
        manager.complete_step(task.task_id, 0, "unexpected")
