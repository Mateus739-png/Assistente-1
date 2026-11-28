import logging
import math
from numbers import Real

from pycaw.pycaw import AudioUtilities


logger = logging.getLogger(__name__)


class AudioControlError(RuntimeError):
    """Falha segura de acesso ao dispositivo principal de áudio do Windows."""


def _validar_numero(valor, nome="volume"):
    if isinstance(valor, bool) or not isinstance(valor, Real) or not math.isfinite(float(valor)):
        raise ValueError(f"{nome} precisa ser um número finito.")
    return float(valor)


def obter_dispositivo():
    try:
        dispositivos = AudioUtilities.GetSpeakers()
        endpoint = dispositivos.EndpointVolume
        if endpoint is None:
            raise RuntimeError("O dispositivo principal não possui endpoint de volume.")
        return endpoint
    except Exception as erro:
        logger.exception("Falha ao localizar dispositivo principal de áudio")
        raise AudioControlError("O dispositivo de áudio principal está indisponível.") from erro


def _ler_volume(endpoint):
    try:
        escalar = float(endpoint.GetMasterVolumeLevelScalar())
        if not math.isfinite(escalar):
            raise ValueError("O dispositivo retornou um volume inválido.")
        escalar = max(0.0, min(1.0, escalar))
        return round(escalar * 100)
    except Exception as erro:
        logger.exception("Falha ao ler o volume principal do Windows")
        raise AudioControlError("Não consegui verificar o volume do Windows.") from erro


def obter_volume():
    volume = obter_dispositivo()
    return _ler_volume(volume)


def definir_volume(valor):
    solicitado = _validar_numero(valor)
    valor = round(max(0.0, min(100.0, solicitado)))
    volume = obter_dispositivo()
    try:
        volume.SetMasterVolumeLevelScalar(valor / 100, None)
    except Exception as erro:
        logger.exception("Falha ao definir o volume principal para %s%%", valor)
        raise AudioControlError("Não consegui alterar o volume do Windows.") from erro
    confirmado = _ler_volume(volume)
    if abs(confirmado - valor) > 1:
        logger.error("Volume solicitado %s%%, leitura após escrita %s%%", valor, confirmado)
        raise AudioControlError("O Windows não confirmou o novo volume.")
    return f"Volume agora em {confirmado}%."


def ajustar_volume(delta):
    delta = _validar_numero(delta, "variação de volume")
    atual = obter_volume()
    return definir_volume(max(0, min(100, atual + delta)))


def aumentar_volume(pontos=10):
    pontos = _validar_numero(pontos, "aumento de volume")
    if pontos < 0:
        raise ValueError("O aumento precisa ser positivo.")
    return ajustar_volume(pontos)


def diminuir_volume(pontos=10):
    pontos = _validar_numero(pontos, "redução de volume")
    if pontos < 0:
        raise ValueError("A redução precisa ser positiva.")
    return ajustar_volume(-pontos)


def falar_volume():
    return f"O volume está em {obter_volume()}%."


def mutar_volume():
    volume = obter_dispositivo()
    try:
        volume.SetMute(1, None)
        if not bool(volume.GetMute()):
            raise AudioControlError("O Windows não confirmou o mudo.")
        return "Computador silenciado."
    except AudioControlError:
        raise
    except Exception as erro:
        logger.exception("Falha ao silenciar o volume principal")
        raise AudioControlError("Não consegui silenciar o computador.") from erro


def desmutar_volume():
    volume = obter_dispositivo()
    try:
        volume.SetMute(0, None)
        if bool(volume.GetMute()):
            raise AudioControlError("O Windows não confirmou a reativação do áudio.")
        return "Som reativado."
    except AudioControlError:
        raise
    except Exception as erro:
        logger.exception("Falha ao reativar o volume principal")
        raise AudioControlError("Não consegui reativar o som.") from erro


# ==========================================================
# VOLUME POR APLICATIVO
# ==========================================================

def encontrar_aplicativo(nome):
    sessoes = AudioUtilities.GetAllSessions()

    for sessao in sessoes:
        processo = sessao.Process

        if processo is None:
            continue

        if processo.name().lower() == nome.lower():
            return sessao.SimpleAudioVolume

    return None


def mutar_aplicativo(nome):
    volume = encontrar_aplicativo(nome)

    if volume is None:
        return f"{nome} não está aberto ou não possui áudio."

    volume.SetMute(1, None)

    return f"{nome} mutado."


def desmutar_aplicativo(nome):
    volume = encontrar_aplicativo(nome)

    if volume is None:
        return f"{nome} não está aberto ou não possui áudio."

    volume.SetMute(0, None)

    return f"{nome} desmutado."


def mutar_spotify():
    return mutar_aplicativo("Spotify.exe")


def desmutar_spotify():
    return desmutar_aplicativo("Spotify.exe")


def mutar_discord():
    return mutar_aplicativo("Discord.exe")


def desmutar_discord():
    return desmutar_aplicativo("Discord.exe")
