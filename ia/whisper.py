import subprocess
import re
import logging

import soundfile as sf


logger = logging.getLogger(__name__)

WHISPER = r"C:\Users\User\Downloads\whisper-cli.exe"
WHISPER_MODEL = r"C:\Users\User\Downloads\ggml-medium.bin"


def transcrever(audio):
    comando = [
        WHISPER,
        "-m", WHISPER_MODEL,
        "-f", audio,

        "-l", "pt",
        "-nt",
        "-np",

        "--temperature", "0",
        "--temperature-inc", "0.2",

        "--max-context", "0",
        "--max-len", "0",

        "--print-progress", "false"
    ]

    try:
        try:
            duracao = float(sf.info(audio).duration)
        except (OSError, RuntimeError, TypeError, ValueError):
            duracao = None
        resultado = subprocess.run(
            comando,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        logger.exception("Falha ao iniciar o Whisper para %s", audio)
        return ""

    stderr = (getattr(resultado, "stderr", "") or "").strip()
    logger.info(
        "Whisper finalizado: arquivo=%s duracao=%s returncode=%s",
        audio,
        f"{duracao:.3f}s" if duracao is not None else "desconhecida",
        resultado.returncode,
    )

    # Um processo que falhou ou não produziu saída não deve ser encaminhado
    # ao interpretador como se fosse uma transcrição válida.
    if resultado.returncode != 0 or not resultado.stdout:
        logger.error(
            "Whisper sem transcricao valida: arquivo=%s returncode=%s stderr=%s",
            audio,
            resultado.returncode,
            stderr or "(vazio)",
        )
        return ""

    texto = resultado.stdout.strip()
    if not texto:
        logger.error(
            "Whisper retornou stdout vazio: arquivo=%s stderr=%s",
            audio,
            stderr or "(vazio)",
        )
        return ""

    texto = re.sub(
        r"\[\d\d:\d\d:\d\d\.\d\d\d --> \d\d:\d\d:\d\d\.\d\d\d\]",
        "",
        texto
    )

    texto = texto.replace("\n", " ")
    texto = re.sub(r"\s+", " ", texto)

    return texto.strip()
