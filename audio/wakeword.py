import sounddevice as sd
import numpy as np
import time
from openwakeword.model import Model
from audio.gravacao import obter_dispositivo_microfone, _validar_taxa_e_canais, AudioCaptureError

SAMPLE_RATE = 16000
CHUNK = 1280

THRESHOLD = 0.60
CONSECUTIVE_HITS = 2

model = Model(
    wakeword_models=["hey_jarvis"],
    inference_framework="onnx"
)


def limpar_microfone(stream, segundos=1.5):

    blocos = int((SAMPLE_RATE * segundos) / CHUNK)

    for _ in range(blocos):
        stream.read(CHUNK)


def detectar_wakeword(device=None):

    acertos = 0

    print("👂 Aguardando: Hey Jarvis...")

    try:
        dispositivo = obter_dispositivo_microfone(device)
        _validar_taxa_e_canais(dispositivo, 1, dtype="int16")
    except AudioCaptureError as erro:
        raise RuntimeError(f"Microfone indisponível para a palavra de ativação: {erro}") from erro
    try:
        stream_context = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=CHUNK,
            device=dispositivo,
        )
    except Exception as erro:
        raise RuntimeError("Não foi possível abrir o microfone para a palavra de ativação.") from erro

    try:
        with stream_context as stream:

            # Descarta o áudio que ficou no buffer
            limpar_microfone(stream, 1.5)

            # Reinicia o estado do modelo
            model.reset()

            while True:

                audio, _ = stream.read(CHUNK)

                audio = np.squeeze(audio)
                if audio.size == 0:
                    continue

                resultado = model.predict(audio)

                if not resultado:
                    continue

                confianca = max(resultado.values())

                if confianca >= THRESHOLD:

                    acertos += 1

                    print(
                        f"\r🎯 {confianca:.2f} "
                        f"({acertos}/{CONSECUTIVE_HITS})",
                        end="",
                        flush=True
                    )

                    if acertos >= CONSECUTIVE_HITS:

                        print()
                        print("🚀 WAKE WORD DETECTADA!")
                        print()

                        return True

                else:

                    acertos = 0
    except Exception as erro:
        raise RuntimeError("Falha ao ler o microfone durante a detecção da palavra de ativação.") from erro
