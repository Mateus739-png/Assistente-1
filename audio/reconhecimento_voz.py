import os
import tempfile
import torch
import soundfile as sf

from speechbrain.inference.speaker import SpeakerRecognition


PASTA_MODELO = r"C:\Users\User\Downloads\Assistente\modelos\spkrec-ecapa-voxceleb"
ARQUIVO_PERFIL = r"C:\Users\User\Downloads\Assistente\audio\perfil_mateus.pt"

SAMPLE_RATE = 16000
DIMENSAO_EMBEDDING = 192
LIMIAR = 0.45
USUARIO_RECONHECIDO = "Mateus"
USUARIO_DESCONHECIDO = "desconhecido"
CONFIANCA_INSUFICIENTE = "confianca_insuficiente"

# O perfil é um tensor normalizado salvo diretamente por torch.save().
# O cache é invalidado quando o arquivo muda, inclusive após novo cadastro.
_perfil_cache = None
_perfil_cache_stat = None


print("🔎 Carregando reconhecimento de voz...")

modelo = SpeakerRecognition.from_hparams(
    source="speechbrain/spkrec-ecapa-voxceleb",
    savedir=PASTA_MODELO
)

print("✅ Reconhecimento de voz carregado.")


def carregar_audio(caminho):

    audio, taxa = sf.read(
        caminho,
        dtype="float32"
    )

    audio = torch.from_numpy(audio)

    if audio.ndim > 1:
        audio = audio.mean(dim=1)

    audio = audio.unsqueeze(0)

    if taxa != SAMPLE_RATE:
        raise ValueError(
            f"Áudio precisa estar em {SAMPLE_RATE} Hz, "
            f"mas está em {taxa} Hz."
        )

    return audio


def gerar_embedding(caminho):

    audio = carregar_audio(caminho)

    with torch.no_grad():
        embedding = modelo.encode_batch(audio)

    embedding = embedding.squeeze()

    embedding = _validar_embedding(embedding)
    if embedding is None:
        raise ValueError("Embedding ECAPA inválido: esperado tensor finito de 192 dimensões com norma válida.")
    return embedding


def limpar_cache_perfil():
    """Descarta o perfil carregado, útil após cadastro ou em testes."""
    global _perfil_cache, _perfil_cache_stat
    _perfil_cache = None
    _perfil_cache_stat = None


def _validar_embedding(embedding):
    """Valida e normaliza um embedding ECAPA-voxceleb."""
    if not isinstance(embedding, torch.Tensor) or embedding.ndim != 1:
        return None
    if embedding.shape[0] != DIMENSAO_EMBEDDING:
        return None
    embedding = embedding.detach().to(dtype=torch.float32, device="cpu")
    if not torch.isfinite(embedding).all():
        return None
    norma = torch.linalg.vector_norm(embedding)
    if not torch.isfinite(norma) or norma.item() == 0:
        return None
    return torch.nn.functional.normalize(embedding, p=2, dim=0)


def _validar_perfil(perfil):
    """Valida o formato legado e devolve um tensor normalizado."""
    return _validar_embedding(perfil)


def carregar_perfil():
    """Carrega e valida o perfil persistido, com cache por metadados do arquivo.

    Retorna ``None`` quando o perfil não existe ou não é compatível. Erros de
    desserialização não são escondidos no log, mas não derrubam a autenticação.
    """
    global _perfil_cache, _perfil_cache_stat
    try:
        estatisticas = os.stat(ARQUIVO_PERFIL)
    except OSError:
        limpar_cache_perfil()
        return None

    assinatura = (estatisticas.st_mtime_ns, estatisticas.st_size)
    if _perfil_cache is not None and _perfil_cache_stat == assinatura:
        return _perfil_cache.clone()

    try:
        perfil = torch.load(ARQUIVO_PERFIL, map_location="cpu", weights_only=True)
    except TypeError:
        # Compatibilidade com versões do PyTorch sem weights_only.
        try:
            perfil = torch.load(ARQUIVO_PERFIL, map_location="cpu")
        except Exception:
            limpar_cache_perfil()
            return None
    except Exception:
        limpar_cache_perfil()
        return None

    perfil = _validar_perfil(perfil)
    if perfil is None:
        limpar_cache_perfil()
        return None
    _perfil_cache = perfil
    _perfil_cache_stat = assinatura
    return perfil.clone()


def cadastrar_voz(arquivos):

    embeddings = []

    for arquivo in arquivos:

        if not os.path.exists(arquivo):
            continue

        print(f"🔎 Analisando: {arquivo}")

        try:
            embedding = _validar_embedding(gerar_embedding(arquivo))
        except Exception:
            return False
        if embedding is None:
            return False

        embeddings.append(
            embedding
        )

    if not embeddings:
        print("❌ Nenhuma gravação encontrada.")
        return False

    perfil = torch.stack(
        embeddings
    ).mean(dim=0)

    perfil = torch.nn.functional.normalize(
        perfil,
        p=2,
        dim=0
    )

    os.makedirs(
        os.path.dirname(ARQUIVO_PERFIL),
        exist_ok=True
    )

    # Gravação atômica: uma autenticação concorrente só enxerga o arquivo
    # anterior ou o novo perfil completo.
    pasta = os.path.dirname(ARQUIVO_PERFIL) or "."
    fd, temporario = tempfile.mkstemp(prefix="perfil_mateus_", suffix=".pt", dir=pasta)
    os.close(fd)
    try:
        torch.save(perfil, temporario)
        os.replace(temporario, ARQUIVO_PERFIL)
    finally:
        if os.path.exists(temporario):
            os.unlink(temporario)
    limpar_cache_perfil()

    print()
    print("✅ Voz cadastrada com sucesso.")
    print(f"📁 Perfil: {ARQUIVO_PERFIL}")

    return True

def identificar_voz(arquivo):

    if not os.path.exists(arquivo):
        return USUARIO_DESCONHECIDO, 0.0

    try:
        embedding_novo = _validar_embedding(gerar_embedding(arquivo))
        if embedding_novo is None:
            return CONFIANCA_INSUFICIENTE, 0.0
    except Exception:
        return CONFIANCA_INSUFICIENTE, 0.0
    perfil = carregar_perfil()
    perfil_existe = os.path.exists(ARQUIVO_PERFIL)

    if perfil is not None:
        try:
            similaridade = torch.nn.functional.cosine_similarity(
                perfil.unsqueeze(0), embedding_novo.unsqueeze(0)
            ).item()
        except Exception:
            return CONFIANCA_INSUFICIENTE, 0.0
        if similaridade >= LIMIAR:
            return USUARIO_RECONHECIDO, similaridade
        return USUARIO_DESCONHECIDO, similaridade

    # Mantém compatibilidade com instalações antigas que ainda não possuem
    # perfil persistido. Um arquivo existente, mas inválido, não usa amostras
    # silenciosamente: exige novo cadastro e evita uma autenticação ambígua.
    if perfil_existe:
        return CONFIANCA_INSUFICIENTE, 0.0

    pasta_vozes = os.path.join(
        os.path.dirname(ARQUIVO_PERFIL),
        "vozes_mateus"
    )

    arquivos_referencia = [
        os.path.join(pasta_vozes, "voz_1.wav"),
        os.path.join(pasta_vozes, "voz_2.wav"),
        os.path.join(pasta_vozes, "voz_3.wav"),
        os.path.join(pasta_vozes, "voz_4.wav"),
        os.path.join(pasta_vozes, "voz_5.wav"),
    ]

    resultados = []

    for referencia in arquivos_referencia:

        if not os.path.exists(referencia):
            continue

        try:
            embedding_referencia = _validar_embedding(gerar_embedding(referencia))
        except Exception:
            return CONFIANCA_INSUFICIENTE, 0.0
        if embedding_referencia is None:
            return CONFIANCA_INSUFICIENTE, 0.0

        similaridade = torch.nn.functional.cosine_similarity(
            embedding_referencia.unsqueeze(0),
            embedding_novo.unsqueeze(0)
        ).item()

        resultados.append(
            similaridade
        )

    if not resultados:
        return CONFIANCA_INSUFICIENTE, 0.0

    # Ordena da maior para a menor
    resultados.sort(reverse=True)

    # Usa as 3 melhores comparações
    melhores = resultados[:3]

    media_melhores = sum(melhores) / len(melhores)

    # Limite provisório baseado nos seus testes
    if media_melhores >= LIMIAR:
        return USUARIO_RECONHECIDO, media_melhores

    return USUARIO_DESCONHECIDO, media_melhores
