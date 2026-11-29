from types import SimpleNamespace

from ia import whisper


def _resultado(stdout="", returncode=0, stderr=""):
    return SimpleNamespace(stdout=stdout, returncode=returncode, stderr=stderr)


def test_transcrever_forca_portugues_e_preserva_parametros(monkeypatch):
    chamada = {}

    def executar(comando, **kwargs):
        chamada["comando"] = comando
        chamada["kwargs"] = kwargs
        return _resultado("Abrir o Spotify.")

    monkeypatch.setattr(whisper.subprocess, "run", executar)

    assert whisper.transcrever("voz.wav") == "Abrir o Spotify."
    assert chamada["comando"][chamada["comando"].index("-l") + 1] == "pt"
    assert "--temperature" in chamada["comando"]
    assert chamada["comando"][chamada["comando"].index("--temperature") + 1] == "0"
    assert chamada["kwargs"]["check"] is False


def test_transcrever_retorna_vazio_para_saida_vazia(monkeypatch):
    monkeypatch.setattr(
        whisper.subprocess,
        "run",
        lambda *args, **kwargs: _resultado("\n"),
    )

    assert whisper.transcrever("voz.wav") == ""


def test_transcrever_retorna_vazio_quando_whisper_falha(monkeypatch):
    monkeypatch.setattr(
        whisper.subprocess,
        "run",
        lambda *args, **kwargs: _resultado("texto parcial", returncode=1),
    )

    assert whisper.transcrever("voz.wav") == ""


def test_transcrever_registra_stderr_quando_whisper_falha(monkeypatch, caplog):
    monkeypatch.setattr(
        whisper.subprocess,
        "run",
        lambda *args, **kwargs: _resultado("", returncode=2, stderr="modelo ausente"),
    )

    with caplog.at_level("ERROR"):
        assert whisper.transcrever("voz.wav") == ""

    assert "modelo ausente" in caplog.text


def test_transcrever_normaliza_saida_valida(monkeypatch):
    monkeypatch.setattr(
        whisper.subprocess,
        "run",
        lambda *args, **kwargs: _resultado(
            "[00:00:00.000 --> 00:00:01.000] Abrir\n o Spotify.\n"
        ),
    )

    assert whisper.transcrever("voz.wav") == "Abrir o Spotify."


def test_transcrever_retorna_vazio_se_executavel_nao_puder_ser_iniciado(monkeypatch):
    def falhar(*args, **kwargs):
        raise OSError("executável ausente")

    monkeypatch.setattr(whisper.subprocess, "run", falhar)

    assert whisper.transcrever("voz.wav") == ""
