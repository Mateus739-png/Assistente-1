"""Regras seguras para candidatos de memória e pedidos de esquecimento."""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata


def _plain(text: str) -> str:
    value = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in value if not unicodedata.combining(char))


@dataclass(frozen=True)
class MemoryCandidate:
    content: str
    kind: str
    project: str | None = None
    tags: tuple[str, ...] = ()
    reason: str = "potential_information"
    requires_confirmation: bool = True


class MemoryIntelligence:
    """Extrai apenas sinais claros; nunca persiste por conta própria."""

    def extract(self, text: str) -> MemoryCandidate | None:
        if not isinstance(text, str) or not text.strip():
            return None
        raw = re.sub(r"\s+", " ", text.strip()).strip(" .!?;")
        plain = _plain(raw)

        explicit = re.match(r"^(?:lembre(?:-se)?|lembra|guarde|guarda|anote|salve|remember|save|store)\s+(?:que|that)?\s*(.+)$", plain)
        if explicit:
            start = raw.casefold().find(explicit.group(1))
            content = raw[start:].strip(" .") if start >= 0 else explicit.group(1).strip(" .")
            return self._candidate(content, plain, "explicit_memory_request")

        preference = re.match(r"^(?:eu\s+)?(?:prefiro|gosto de|i prefer|i like)\s+(.+)$", plain)
        if preference:
            return MemoryCandidate(raw, "preference", tags=("preferência",), reason="preference_signal")

        project = re.search(r"(?:estou trabalhando no projeto|trabalho no projeto|projeto)\s+([\wÀ-ÿ -]{2,60})", raw, re.IGNORECASE)
        if project and any(marker in plain for marker in ("estou trabalhando", "trabalho no", "decidimos", "objetivo", "plano")):
            name = project.group(1).strip(" .")
            return MemoryCandidate(raw, "project", project=name, tags=("projeto",), reason="project_signal")

        if re.match(r"^(?:decidimos|o objetivo e|meu objetivo e|the plan is|we decided)\b", plain):
            return MemoryCandidate(raw, "decision", tags=("plano",), reason="decision_signal")
        return None

    def forget_query(self, text: str) -> str | None:
        if not isinstance(text, str):
            return None
        match = re.match(r"^(?:esquece|esqueca|apague|remova|forget|delete)\s+(?:a\s+)?(?:memoria|memória|memory)\s*(.*)$", text.strip(), re.IGNORECASE)
        if not match:
            return None
        query = match.group(1).strip(" .!?;")
        return query or None

    @staticmethod
    def _candidate(content: str, plain: str, reason: str) -> MemoryCandidate:
        kind = "preference" if any(term in plain for term in ("prefiro", "gosto de", "prefer", "like")) else "information"
        return MemoryCandidate(content or plain, kind, reason=reason)

