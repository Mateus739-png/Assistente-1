import torch
from unittest.mock import Mock

from audio import reconhecimento_voz as voz


def _save_profile(path, values):
    torch.save(torch.as_tensor(values, dtype=torch.float32).clone(), path)


def _embedding(first=1.0):
    values = torch.zeros(192, dtype=torch.float32)
    values[0] = first
    return values


def test_identificar_voz_usa_perfil_persistido_sem_recalcular_referencias(tmp_path, monkeypatch):
    perfil_path = tmp_path / "perfil.pt"
    consulta = tmp_path / "consulta.wav"
    consulta.write_bytes(b"audio")
    _save_profile(perfil_path, _embedding())
    monkeypatch.setattr(voz, "ARQUIVO_PERFIL", str(perfil_path))
    gerar = Mock(return_value=_embedding())
    monkeypatch.setattr(voz, "gerar_embedding", gerar)
    monkeypatch.setattr(voz.os.path, "exists", lambda caminho: True)
    monkeypatch.setattr(voz, "limpar_cache_perfil", voz.limpar_cache_perfil)
    voz.limpar_cache_perfil()

    nome, confianca = voz.identificar_voz(str(consulta))

    assert nome == "Mateus"
    assert confianca > 0.99
    gerar.assert_called_once_with(str(consulta))


def test_perfil_e_reutilizado_no_cache(monkeypatch, tmp_path):
    perfil_path = tmp_path / "perfil.pt"
    _save_profile(perfil_path, _embedding())
    monkeypatch.setattr(voz, "ARQUIVO_PERFIL", str(perfil_path))
    voz.limpar_cache_perfil()
    chamadas = []
    original = voz.torch.load

    def carregar(*args, **kwargs):
        chamadas.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(voz.torch, "load", carregar)
    assert voz.carregar_perfil() is not None
    assert voz.carregar_perfil() is not None
    assert len(chamadas) == 1


def test_perfil_existente_invalido_indica_confianca_insuficiente(tmp_path, monkeypatch):
    perfil_path = tmp_path / "perfil.pt"
    consulta = tmp_path / "consulta.wav"
    consulta.write_bytes(b"audio")
    _save_profile(perfil_path, torch.zeros(192))
    monkeypatch.setattr(voz, "ARQUIVO_PERFIL", str(perfil_path))
    monkeypatch.setattr(voz, "gerar_embedding", lambda caminho: _embedding())
    monkeypatch.setattr(voz, "limpar_cache_perfil", voz.limpar_cache_perfil)
    voz.limpar_cache_perfil()

    nome, confianca = voz.identificar_voz(str(consulta))

    assert nome == "confianca_insuficiente"
    assert confianca == 0.0


def test_cadastro_invalida_cache_e_grava_tensor_atomico(tmp_path, monkeypatch):
    perfil_path = tmp_path / "perfil.pt"
    amostra = tmp_path / "voz.wav"
    amostra.write_bytes(b"audio")
    monkeypatch.setattr(voz, "ARQUIVO_PERFIL", str(perfil_path))
    monkeypatch.setattr(voz, "gerar_embedding", lambda caminho: _embedding())
    voz.limpar_cache_perfil()

    assert voz.cadastrar_voz([str(amostra)]) is True
    perfil = torch.load(perfil_path, map_location="cpu", weights_only=True)
    assert torch.allclose(perfil, _embedding())
    assert voz.carregar_perfil() is not None


def test_perfil_com_dimensao_incorreta_e_rejeitado(tmp_path, monkeypatch):
    perfil_path = tmp_path / "perfil.pt"
    consulta = tmp_path / "consulta.wav"
    consulta.write_bytes(b"audio")
    _save_profile(perfil_path, torch.zeros(191))
    monkeypatch.setattr(voz, "ARQUIVO_PERFIL", str(perfil_path))
    monkeypatch.setattr(voz, "gerar_embedding", lambda _: _embedding())
    voz.limpar_cache_perfil()

    assert voz.carregar_perfil() is None
    assert voz.identificar_voz(str(consulta)) == ("confianca_insuficiente", 0.0)


def test_embedding_com_dimensao_incorreta_nao_autentica(tmp_path, monkeypatch):
    perfil_path = tmp_path / "perfil.pt"
    consulta = tmp_path / "consulta.wav"
    consulta.write_bytes(b"audio")
    _save_profile(perfil_path, _embedding())
    monkeypatch.setattr(voz, "ARQUIVO_PERFIL", str(perfil_path))
    monkeypatch.setattr(voz, "gerar_embedding", lambda _: torch.zeros(191))
    voz.limpar_cache_perfil()

    assert voz.identificar_voz(str(consulta)) == ("confianca_insuficiente", 0.0)


def test_embedding_com_nan_ou_infinito_nao_autentica(tmp_path, monkeypatch):
    perfil_path = tmp_path / "perfil.pt"
    consulta = tmp_path / "consulta.wav"
    consulta.write_bytes(b"audio")
    _save_profile(perfil_path, _embedding())
    monkeypatch.setattr(voz, "ARQUIVO_PERFIL", str(perfil_path))
    invalido = _embedding()
    invalido[0] = float("nan")
    monkeypatch.setattr(voz, "gerar_embedding", lambda _: invalido)
    voz.limpar_cache_perfil()
    assert voz.identificar_voz(str(consulta)) == ("confianca_insuficiente", 0.0)

    invalido[0] = float("inf")
    assert voz.identificar_voz(str(consulta)) == ("confianca_insuficiente", 0.0)


def test_audio_inexistente_e_desconhecido(tmp_path, monkeypatch):
    monkeypatch.setattr(voz, "ARQUIVO_PERFIL", str(tmp_path / "perfil.pt"))
    voz.limpar_cache_perfil()
    assert voz.identificar_voz(str(tmp_path / "nao_existe.wav")) == ("desconhecido", 0.0)


def test_falha_na_geracao_do_embedding_nao_autentica(tmp_path, monkeypatch):
    perfil_path = tmp_path / "perfil.pt"
    consulta = tmp_path / "consulta.wav"
    consulta.write_bytes(b"audio")
    _save_profile(perfil_path, _embedding())
    monkeypatch.setattr(voz, "ARQUIVO_PERFIL", str(perfil_path))
    monkeypatch.setattr(voz, "gerar_embedding", Mock(side_effect=RuntimeError("modelo indisponivel")))
    voz.limpar_cache_perfil()

    assert voz.identificar_voz(str(consulta)) == ("confianca_insuficiente", 0.0)


def test_voz_desconhecida_nao_supera_limiar(tmp_path, monkeypatch):
    perfil_path = tmp_path / "perfil.pt"
    consulta = tmp_path / "consulta.wav"
    consulta.write_bytes(b"audio")
    _save_profile(perfil_path, _embedding())
    monkeypatch.setattr(voz, "ARQUIVO_PERFIL", str(perfil_path))
    desconhecido = _embedding()
    desconhecido[0] = -1.0
    monkeypatch.setattr(voz, "gerar_embedding", lambda _: desconhecido)
    voz.limpar_cache_perfil()

    nome, confianca = voz.identificar_voz(str(consulta))
    assert nome == "desconhecido"
    assert confianca < voz.LIMIAR


def test_perfil_corrompido_nao_autentica(tmp_path, monkeypatch):
    perfil_path = tmp_path / "perfil.pt"
    consulta = tmp_path / "consulta.wav"
    consulta.write_bytes(b"audio")
    perfil_path.write_bytes(b"arquivo torch corrompido")
    monkeypatch.setattr(voz, "ARQUIVO_PERFIL", str(perfil_path))
    monkeypatch.setattr(voz, "gerar_embedding", lambda _: _embedding())
    voz.limpar_cache_perfil()

    assert voz.identificar_voz(str(consulta)) == ("confianca_insuficiente", 0.0)


def test_gerar_embedding_rejeita_saida_invalida(monkeypatch):
    monkeypatch.setattr(voz, "carregar_audio", lambda _: torch.zeros(1, 160))
    monkeypatch.setattr(voz.modelo, "encode_batch", lambda _: torch.zeros(1, 1, 191))

    try:
        voz.gerar_embedding("audio.wav")
    except ValueError as erro:
        assert "192" in str(erro)
    else:
        raise AssertionError("embedding inválido foi aceito")
