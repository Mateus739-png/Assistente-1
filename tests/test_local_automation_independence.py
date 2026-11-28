from unittest.mock import Mock, patch

import automacoes
from automacoes import app_manager, local_executor


def test_recognized_volume_command_uses_local_executor_without_http(monkeypatch):
    monkeypatch.setattr(automacoes, "confirmacao_pendente", None)
    with patch.object(local_executor, "definir_volume", return_value="Volume agora em 40%.") as set_volume, patch("ia.qwen.requests.post") as http:
        result = automacoes.executar_comando("Coloca o volume em 40%")

    assert result == "Volume agora em 40%."
    set_volume.assert_called_once_with(40)
    http.assert_not_called()


def test_recognized_app_command_uses_local_executor_without_http(monkeypatch):
    monkeypatch.setattr(automacoes, "confirmacao_pendente", None)
    with patch.object(app_manager, "abrir_aplicativo", return_value="Firefox aberto e verificado.") as launch, patch("ia.qwen.requests.post") as http:
        result = automacoes.executar_comando("Open Firefox")

    assert result == "Firefox aberto e verificado."
    launch.assert_called_once_with("firefox")
    http.assert_not_called()


def test_public_local_volume_command_does_not_use_qwen_http(monkeypatch):
    from automacoes.perfil_publico import executar_comando_publico

    with patch.object(local_executor, "ajustar_volume", return_value="Volume agora em 45%.") as adjust, patch("ia.qwen.requests.post") as http:
        result = executar_comando_publico("Aumenta 10 pontos")

    assert result == "Volume agora em 45%."
    adjust.assert_called_once_with(10)
    http.assert_not_called()


def test_out_of_range_local_volume_returns_clarification_without_ai():
    with patch("ia.qwen.requests.post") as http:
        result = automacoes.executar_comando("Coloca o volume em 140%")
    assert "0 e 100" in result
    http.assert_not_called()


def test_public_profile_never_terminates_registered_processes(monkeypatch):
    from automacoes.perfil_publico import executar_comando_publico

    terminate = Mock()
    monkeypatch.setattr(app_manager, "encerrar_aplicativo", terminate)
    result = executar_comando_publico("Encerra o Chrome")

    assert "perfil privado" in result
    terminate.assert_not_called()
