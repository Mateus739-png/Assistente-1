import time
import threading

import numpy as np
import sounddevice as sd
import soundfile as sf

SAMPLE_RATE = 16000
CHANNELS = 1
AUDIO_FILE = r"C:\Users\User\Downloads\Assistente\voz_temp.wav"
AULA_FILE = r"C:\Users\User\Downloads\Assistente\aula_teams.wav"

# Configurações
SILENCIO_SEGUNDOS = 0.8
TEMPO_MAXIMO = 8
TEMPO_MINIMO = 0.4

# Sensibilidade do microfone
LIMIAR_RMS = 0.015
LIMIAR_CONTINUIDADE_RMS = LIMIAR_RMS * 1.35
MARGEM_SILENCIO_SEGUNDOS = 0.15
LIMIAR_CORTE_RMS = 0.003


class AudioCaptureError(RuntimeError):
    """Erro controlado ao abrir ou obter áudio de um dispositivo."""


def _dispositivo_padrao_entrada():
    padrao = getattr(sd.default, "device", None)
    # sounddevice retorna um _InputOutputPair ([entrada, saída]). Não
    # dependemos da classe privada: basta extrair o primeiro item quando o
    # valor expõe acesso por índice, preservando compatibilidade com tuple/list
    # e com objetos equivalentes usados em testes.
    if not isinstance(padrao, (int, np.integer)) and hasattr(padrao, "__getitem__"):
        try:
            padrao = padrao[0]
        except (IndexError, KeyError, TypeError):
            padrao = None
    if padrao is None or padrao == -1:
        raise AudioCaptureError("Nenhum microfone de entrada está configurado.")
    if not isinstance(padrao, (int, np.integer)):
        raise AudioCaptureError("O índice do microfone padrão é inválido.")
    return int(padrao)


def _validar_dispositivo_entrada(device):
    indice = _dispositivo_padrao_entrada() if device is None else device
    try:
        try:
            informacoes = sd.query_devices(indice)
        except TypeError:
            informacoes = sd.query_devices()[indice]
    except Exception as erro:
        raise AudioCaptureError("O dispositivo de áudio não está disponível.") from erro
    if isinstance(informacoes, dict):
        canais = informacoes.get("max_input_channels")
        if canais is not None and canais < 1:
            raise AudioCaptureError("O dispositivo selecionado não possui entrada de áudio.")
    return indice


def obter_dispositivo_microfone(device=None):
    """Retorna o microfone escolhido ou o padrão, sem procurar cabos virtuais."""
    return _validar_dispositivo_entrada(device)


def _validar_taxa_e_canais(device, canais, dtype="float32"):
    verificar = getattr(sd, "check_input_settings", None)
    if verificar is None:
        return
    try:
        verificar(device=device, channels=canais, dtype=dtype, samplerate=SAMPLE_RATE)
    except Exception as erro:
        raise AudioCaptureError(
            f"O dispositivo não aceita áudio em {SAMPLE_RATE} Hz com {canais} canal(is)."
        ) from erro


def _aparar_silencio_conservador(audio, sample_rate=SAMPLE_RATE):
    """Remove somente trechos muito baixos, mantendo margem antes e depois da fala."""
    dados = np.asarray(audio, dtype=np.float32)
    if dados.ndim > 1:
        dados = np.mean(dados, axis=1)
    dados = np.nan_to_num(dados, nan=0.0, posinf=1.0, neginf=-1.0)
    dados = np.clip(dados, -1.0, 1.0)
    if dados.size == 0:
        return dados

    tamanho_frame = max(1, int(sample_rate * 0.01))
    quantidade = dados.size // tamanho_frame
    if quantidade == 0:
        return dados
    frames = dados[: quantidade * tamanho_frame].reshape(quantidade, tamanho_frame)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    ativos = np.flatnonzero(rms >= LIMIAR_CORTE_RMS)
    if ativos.size == 0:
        return dados

    margem = int(sample_rate * MARGEM_SILENCIO_SEGUNDOS)
    inicio = max(0, int(ativos[0] * tamanho_frame) - margem)
    fim = min(dados.size, int((ativos[-1] + 1) * tamanho_frame) + margem)
    return dados[inicio:fim]


def _salvar_wav_pcm16(caminho, audio):
    try:
        sf.write(caminho, audio, SAMPLE_RATE, format="WAV", subtype="PCM_16")
    except Exception as erro:
        raise AudioCaptureError("Falha ao salvar o audio capturado.") from erro


def listar_dispositivos():
    try:
        return sd.query_devices()
    except Exception as erro:
        raise RuntimeError(f"Não foi possível listar os dispositivos de áudio: {erro}") from erro


def encontrar_dispositivo_vb_cable():
    try:
        dispositivos = listar_dispositivos()
    except Exception:
        return None

    # O áudio da aula do Teams precisa vir pelo OUTPUT do VB-Cable,
    # não pelo INPUT do virtual cable, que normalmente é um canal 16ch
    # e não aceita a configuração usada pela gravação da aula.
    candidatos = []
    for indice, dispositivo in enumerate(dispositivos):
        nome = str(dispositivo).lower()
        if isinstance(dispositivo, dict):
            nome = str(dispositivo.get("name", "")).lower()

        if "cable" in nome and "output" in nome:
            candidatos.append(indice)

    # Não escolhe outro cabo virtual por aproximação.
    return candidatos[0] if len(candidatos) == 1 else None


def gravar_audio(device=None, tempo_maximo=TEMPO_MAXIMO, caminho=AUDIO_FILE, canais=None, fonte="microfone"):
    """Grava um comando do microfone ou uma fonte virtual explicitamente pedida."""
    if canais is None:
        canais = 2 if fonte == "vb_cable" else CHANNELS

    if fonte == "vb_cable":
        if device is None:
            raise AudioCaptureError("Nenhum dispositivo VB-Cable foi selecionado.")
        dispositivo = _validar_dispositivo_entrada(device)
        print("Capturando ?udio do dispositivo virtual selecionado.")
    else:
        dispositivo = obter_dispositivo_microfone(device)
        print("OUVINDO... Fale seu comando.")

    _validar_taxa_e_canais(dispositivo, canais)
    blocos = []
    bloco_tamanho = 320
    inicio = time.time()
    inicio_fala = None
    ultimo_som = time.time()
    silencio_acumulado = 0.0
    duracao_bloco = bloco_tamanho / SAMPLE_RATE

    try:
        stream_context = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=canais,
            dtype="float32",
            blocksize=bloco_tamanho,
            device=dispositivo,
        )
        with stream_context as stream:
            while True:
                audio, _ = stream.read(bloco_tamanho)
                audio = np.squeeze(audio)
                if audio.size == 0:
                    continue
                rms = np.sqrt(np.mean(audio ** 2))
                agora = time.time()
                if fonte != "vb_cable":
                    if rms >= LIMIAR_RMS:
                        if inicio_fala is None:
                            inicio_fala = agora
                            print("Voz detectada...")
                        if rms >= LIMIAR_CONTINUIDADE_RMS:
                            ultimo_som = agora
                            silencio_acumulado = 0.0
                        else:
                            # Ruido proximo do limiar conta como meia pausa.
                            silencio_acumulado += duracao_bloco * 0.5
                    elif inicio_fala is not None:
                        silencio_acumulado += max(duracao_bloco, agora - ultimo_som)
                        ultimo_som = agora
                    if inicio_fala is not None and silencio_acumulado >= SILENCIO_SEGUNDOS:
                        print("Sil?ncio detectado.")
                        break
                else:
                    if inicio_fala is None:
                        inicio_fala = agora
                        print("Capturando ?udio da fonte virtual...")
                    ultimo_som = agora
                if agora - inicio >= tempo_maximo:
                    print("Tempo m?ximo atingido.")
                    break
                blocos.append(audio.copy())
    except AudioCaptureError:
        raise
    except Exception as erro:
        raise AudioCaptureError("N?o foi poss?vel capturar ?udio do dispositivo selecionado.") from erro

    if not blocos:
        raise AudioCaptureError("Nenhum ?udio capturado; verifique o dispositivo e tente novamente.")
    if fonte != "vb_cable" and inicio_fala is None:
        raise AudioCaptureError("Nenhuma fala detectada; o microfone ficou em silencio.")
    gravacao = _aparar_silencio_conservador(np.concatenate(blocos))
    if len(gravacao) / SAMPLE_RATE < TEMPO_MINIMO:
        raise AudioCaptureError("O ?udio capturado foi muito curto ou cont?m apenas sil?ncio.")
    _salvar_wav_pcm16(caminho, gravacao)
    duracao = len(gravacao) / SAMPLE_RATE
    print(f"Grava??o finalizada ({duracao:.1f}s).")
    return caminho


def gravar_aula_teams(tempo_maximo=600, caminho=AULA_FILE):
    dispositivo = encontrar_dispositivo_vb_cable()
    if dispositivo is None:
        raise AudioCaptureError(
            "VB-Cable n?o est? dispon?vel ou h? mais de um dispositivo compat?vel. "
            "Selecione explicitamente a fonte de ?udio da aula."
        )

    print(f"Dispositivo VB-Cable encontrado no ?ndice {dispositivo}.")
    print("Usando o canal de sa?da do VB-Cable para capturar a aula do Teams.")
    return gravar_audio(
        device=dispositivo,
        tempo_maximo=tempo_maximo,
        caminho=caminho,
        canais=2,
        fonte="vb_cable",
    )


def classificar_comando_aula(texto):
    if texto is None:
        return None

    texto = texto.lower().strip()
    frase = " ".join(texto.split())

    iniciar = (
        "iniciar" in frase or "começar" in frase or "inicie" in frase or "comece" in frase
    ) and (
        "grava" in frase or "gravar" in frase or "gravação" in frase or "aula" in frase
    )

    parar = (
        "parar" in frase or "encerrar" in frase or "terminar" in frase or "finalizar" in frase
    ) and (
        "grava" in frase or "gravar" in frase or "gravação" in frase or "aula" in frase
    )

    if iniciar:
        return "iniciar"
    if parar:
        return "parar"
    return None


def gravar_aula_continua(caminho=AULA_FILE, stop_event=None, max_segundos=3600):
    dispositivo = encontrar_dispositivo_vb_cable()
    if dispositivo is None:
        raise AudioCaptureError(
            "VB-Cable n?o est? dispon?vel ou h? mais de um dispositivo compat?vel."
        )
    dispositivo = _validar_dispositivo_entrada(dispositivo)
    _validar_taxa_e_canais(dispositivo, 2)

    blocos = []
    bloco_tamanho = 320
    inicio = time.time()

    def parar_stream(stream):
        if stop_event is None:
            return
        stop_event.wait()
        try:
            stream.stop()
            print("Parada manual solicitada.")
        except Exception:
            pass

    try:
        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=2,
            dtype="float32",
            blocksize=bloco_tamanho,
            device=dispositivo,
        ) as stream:
            if stop_event is not None:
                monitor = threading.Thread(target=parar_stream, args=(stream,), daemon=True)
                monitor.start()

            while True:
                if stop_event is not None and stop_event.is_set():
                    break
                if time.time() - inicio >= max_segundos:
                    print("Limite m?ximo de grava??o atingido.")
                    break
                try:
                    audio, _ = stream.read(bloco_tamanho)
                except Exception:
                    if stop_event is not None and stop_event.is_set():
                        break
                    raise
                if audio.size == 0:
                    continue
                blocos.append(np.squeeze(audio).copy())
    except AudioCaptureError:
        raise
    except KeyboardInterrupt:
        print("Parada manual via Ctrl+C detectada.")
    except Exception as erro:
        raise AudioCaptureError("N?o foi poss?vel capturar a grava??o cont?nua da aula.") from erro

    if not blocos:
        raise AudioCaptureError("Nenhum ?udio da aula foi capturado.")
    gravacao = _aparar_silencio_conservador(np.concatenate(blocos))
    if len(gravacao) / SAMPLE_RATE < TEMPO_MINIMO:
        raise AudioCaptureError("A grava??o da aula ficou abaixo da dura??o m?nima.")
    _salvar_wav_pcm16(caminho, gravacao)
    print(f"Grava??o da aula finalizada. Arquivo: {caminho}")
    return caminho


# Compatibilidade com o código antigo
# gravar_audio() continua funcionando para comandos por voz.
