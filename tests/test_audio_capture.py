from types import SimpleNamespace

import numpy as np
import pytest

import soundfile as sf

from audio import gravacao
from audio import wakeword


class FakeStream:
    def __init__(self, blocos):
        self.blocos = iter(blocos)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, _size):
        return next(self.blocos), None


def configurar_dispositivo(monkeypatch, indice=3):
    monkeypatch.setattr(gravacao.sd, "default", SimpleNamespace(device=(indice, 0)))
    monkeypatch.setattr(
        gravacao.sd,
        "query_devices",
        lambda *args: {"name": "Microfone fÃ­sico", "max_input_channels": 1},
    )
    monkeypatch.setattr(gravacao.sd, "check_input_settings", lambda **kwargs: None)


def test_comando_usa_microfone_padrao_e_nao_procura_vb_cable(monkeypatch, tmp_path):
    configurar_dispositivo(monkeypatch)
    monkeypatch.setattr(gravacao, "encontrar_dispositivo_vb_cable", lambda: pytest.fail("VB-Cable nÃ£o deve ser consultado"))
    monkeypatch.setattr(gravacao.time, "time", iter([0.0, 0.0, 0.0, 1.0]).__next__)
    stream = FakeStream([np.ones(8000, dtype=np.float32), np.zeros(8000, dtype=np.float32)])
    monkeypatch.setattr(gravacao.sd, "InputStream", lambda **kwargs: (kwargs, stream)[1])

    caminho = tmp_path / "voz.wav"
    assert gravacao.gravar_audio(caminho=str(caminho), tempo_maximo=8) == str(caminho)
    assert caminho.exists()
    info = sf.info(caminho)
    assert info.samplerate == gravacao.SAMPLE_RATE
    assert info.channels == 1
    assert info.subtype == "PCM_16"


def test_dispositivo_vb_cable_so_e_usado_quando_solicitado(monkeypatch, tmp_path):
    configurar_dispositivo(monkeypatch, indice=7)
    monkeypatch.setattr(gravacao.time, "time", iter([0.0, 0.0, 0.0, 1.0]).__next__)
    stream = FakeStream([np.ones(8000, dtype=np.float32), np.ones(8000, dtype=np.float32)])
    recebido = {}

    def abrir(**kwargs):
        recebido.update(kwargs)
        return stream

    monkeypatch.setattr(gravacao.sd, "InputStream", abrir)
    caminho = tmp_path / "aula.wav"
    assert gravacao.gravar_audio(7, caminho=str(caminho), fonte="vb_cable", tempo_maximo=1) == str(caminho)
    assert recebido["device"] == 7
    assert recebido["channels"] == 2


def test_microfone_indisponivel_e_reportado(monkeypatch):
    monkeypatch.setattr(gravacao.sd, "default", SimpleNamespace(device=(-1, 0)))
    with pytest.raises(gravacao.AudioCaptureError, match="microfone"):
        gravacao.obter_dispositivo_microfone()


def test_par_de_dispositivos_sounddevice_extrai_apenas_entrada(monkeypatch):
    class InputOutputPair:
        def __init__(self, entrada, saida):
            self.valores = (entrada, saida)

        def __getitem__(self, indice):
            return self.valores[indice]

    monkeypatch.setattr(gravacao.sd, "default", SimpleNamespace(device=InputOutputPair(1, 4)))
    monkeypatch.setattr(
        gravacao.sd,
        "query_devices",
        lambda indice: {"name": "Microfone Redragon", "max_input_channels": 1},
    )
    assert gravacao.obter_dispositivo_microfone() == 1


@pytest.mark.parametrize("padrao", [None, -1, (None, 4), (-1, 4)])
def test_padrao_sem_entrada_e_rejeitado(monkeypatch, padrao):
    monkeypatch.setattr(gravacao.sd, "default", SimpleNamespace(device=padrao))
    with pytest.raises(gravacao.AudioCaptureError):
        gravacao.obter_dispositivo_microfone()


def test_indice_inexistente_e_rejeitado(monkeypatch):
    monkeypatch.setattr(gravacao.sd, "default", SimpleNamespace(device=(99, 4)))
    monkeypatch.setattr(gravacao.sd, "query_devices", lambda indice: (_ for _ in ()).throw(ValueError("inexistente")))
    with pytest.raises(gravacao.AudioCaptureError, match="disponível"):
        gravacao.obter_dispositivo_microfone()


def test_dispositivo_sem_canais_de_entrada_e_rejeitado(monkeypatch):
    monkeypatch.setattr(gravacao.sd, "default", SimpleNamespace(device=(4, 4)))
    monkeypatch.setattr(
        gravacao.sd,
        "query_devices",
        lambda indice: {"name": "Alto-falantes", "max_input_channels": 0},
    )
    with pytest.raises(gravacao.AudioCaptureError, match="entrada"):
        gravacao.obter_dispositivo_microfone()


def test_microfone_padrao_nao_consulta_seletor_de_vb_cable(monkeypatch):
    configurar_dispositivo(monkeypatch, indice=1)
    monkeypatch.setattr(
        gravacao,
        "encontrar_dispositivo_vb_cable",
        lambda: pytest.fail("VB-Cable não deve ser selecionado automaticamente"),
    )
    assert gravacao.obter_dispositivo_microfone() == 1


def test_taxa_incompativel_e_rejeitada(monkeypatch):
    configurar_dispositivo(monkeypatch)
    monkeypatch.setattr(gravacao.sd, "check_input_settings", lambda **kwargs: (_ for _ in ()).throw(RuntimeError()))
    with pytest.raises(gravacao.AudioCaptureError, match="16000"):
        gravacao.gravar_audio(tempo_maximo=1)


def test_silencio_excessivo_nao_cria_gravacao(monkeypatch, tmp_path):
    configurar_dispositivo(monkeypatch)
    monkeypatch.setattr(gravacao.time, "time", iter([0.0, 0.0, 0.0, 1.0]).__next__)
    monkeypatch.setattr(gravacao.sd, "InputStream", lambda **kwargs: FakeStream([np.zeros(8000, dtype=np.float32), np.zeros(8000, dtype=np.float32)]))
    with pytest.raises(gravacao.AudioCaptureError, match="sil"):
        gravacao.gravar_audio(caminho=str(tmp_path / "silencio.wav"), tempo_maximo=1)


def test_cabo_ambiguo_nao_e_escolhido(monkeypatch):
    monkeypatch.setattr(
        gravacao,
        "listar_dispositivos",
        lambda: [{"name": "CABLE Output A"}, {"name": "CABLE Output B"}],
    )
    assert gravacao.encontrar_dispositivo_vb_cable() is None


def test_gravacao_continua_sem_blocos_falha(monkeypatch, tmp_path):
    configurar_dispositivo(monkeypatch, indice=8)
    monkeypatch.setattr(gravacao, "encontrar_dispositivo_vb_cable", lambda: 8)
    monkeypatch.setattr(gravacao.time, "time", iter([0.0, 1.0]).__next__)
    monkeypatch.setattr(gravacao.sd, "InputStream", lambda **kwargs: FakeStream([]))
    with pytest.raises(gravacao.AudioCaptureError, match="Nenhum"):
        gravacao.gravar_aula_continua(str(tmp_path / "aula.wav"), max_segundos=1)


def test_gravacao_continua_abaixo_da_duracao_minima_falha(monkeypatch, tmp_path):
    configurar_dispositivo(monkeypatch, indice=8)
    monkeypatch.setattr(gravacao, "encontrar_dispositivo_vb_cable", lambda: 8)
    monkeypatch.setattr(gravacao.time, "time", iter([0.0, 0.0, 1.0]).__next__)
    stream = FakeStream([np.ones(320, dtype=np.float32)])
    monkeypatch.setattr(gravacao.sd, "InputStream", lambda **kwargs: stream)
    with pytest.raises(gravacao.AudioCaptureError, match="abaixo"):
        gravacao.gravar_aula_continua(str(tmp_path / "aula.wav"), max_segundos=1)


def test_aula_sem_vb_cable_nao_faz_fallback_para_microfone(monkeypatch):
    monkeypatch.setattr(gravacao, "encontrar_dispositivo_vb_cable", lambda: None)
    monkeypatch.setattr(gravacao, "gravar_audio", lambda *args, **kwargs: pytest.fail("nÃ£o deve usar microfone"))
    with pytest.raises(gravacao.AudioCaptureError, match="VB-Cable"):
        gravacao.gravar_aula_teams()


def test_wakeword_rejeita_taxa_incompativel(monkeypatch):
    monkeypatch.setattr(wakeword, "obter_dispositivo_microfone", lambda _: 1)
    monkeypatch.setattr(
        wakeword,
        "_validar_taxa_e_canais",
        lambda *args, **kwargs: (_ for _ in ()).throw(gravacao.AudioCaptureError("taxa")),
    )
    with pytest.raises(RuntimeError, match="taxa"):
        wakeword.detectar_wakeword()


def test_wakeword_trata_falha_ao_abrir_stream(monkeypatch):
    monkeypatch.setattr(wakeword, "obter_dispositivo_microfone", lambda _: 1)
    monkeypatch.setattr(wakeword, "_validar_taxa_e_canais", lambda *args, **kwargs: None)
    monkeypatch.setattr(wakeword.sd, "InputStream", lambda **kwargs: (_ for _ in ()).throw(RuntimeError("porta")))
    with pytest.raises(RuntimeError, match="abrir o microfone"):
        wakeword.detectar_wakeword()


def test_wakeword_trata_falha_ao_ler_stream(monkeypatch):
    monkeypatch.setattr(wakeword, "obter_dispositivo_microfone", lambda _: 1)
    monkeypatch.setattr(wakeword, "_validar_taxa_e_canais", lambda *args, **kwargs: None)

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, _size):
            raise RuntimeError("dispositivo desconectado")

    monkeypatch.setattr(wakeword.sd, "InputStream", lambda **kwargs: Stream())
    with pytest.raises(RuntimeError, match="Falha ao ler"):
        wakeword.detectar_wakeword()


def test_ruido_proximo_do_limiar_nao_prorroga_ate_o_maximo(monkeypatch, tmp_path):
    configurar_dispositivo(monkeypatch)
    tempos = iter([0.0, 0.0] + [i * 0.02 for i in range(1, 120)])
    monkeypatch.setattr(gravacao.time, "time", lambda: next(tempos))
    ruido = np.full(320, 0.016, dtype=np.float32)
    fala = np.ones(320, dtype=np.float32)
    monkeypatch.setattr(
        gravacao.sd,
        "InputStream",
        lambda **kwargs: FakeStream([fala] + [ruido] * 110),
    )

    caminho = tmp_path / "ruido.wav"
    gravacao.gravar_audio(caminho=str(caminho), tempo_maximo=8)
    assert sf.info(caminho).duration < 8


def test_aparar_silencio_preserva_margem_da_fala():
    silencio = np.zeros(8000, dtype=np.float32)
    fala = np.full(16000, 0.004, dtype=np.float32)
    audio = np.concatenate([silencio, fala, silencio])

    aparado = gravacao._aparar_silencio_conservador(audio)

    assert len(aparado) < len(audio)
    assert len(aparado) >= len(fala)
    assert len(aparado) / gravacao.SAMPLE_RATE >= 1.0


def test_aparar_audio_vazio_e_volume_baixo_sem_amplificar():
    vazio = gravacao._aparar_silencio_conservador(np.array([], dtype=np.float32))
    baixo = np.full(1600, 0.004, dtype=np.float32)

    assert vazio.size == 0
    assert np.max(np.abs(gravacao._aparar_silencio_conservador(baixo))) == pytest.approx(0.004)


