from automacoes.memory_intelligence import MemoryIntelligence


def test_extraction_returns_candidate_without_persisting():
    intelligence = MemoryIntelligence()
    candidate = intelligence.extract("Lembre que prefiro Spotify para música")

    assert candidate is not None
    assert candidate.requires_confirmation is True
    assert candidate.kind == "preference"


def test_projects_and_decisions_are_candidates_but_normal_conversation_is_not():
    intelligence = MemoryIntelligence()
    project = intelligence.extract("Estou trabalhando no projeto Jarvis e o objetivo é indexar arquivos")
    decision = intelligence.extract("Decidimos usar testes com mocks")

    assert project is not None and project.kind == "project"
    assert decision is not None and decision.kind == "decision"
    assert intelligence.extract("Hoje está um dia bonito") is None


def test_forget_query_requires_a_memory_target():
    intelligence = MemoryIntelligence()
    assert intelligence.forget_query("Esquece a memória sobre Spotify") == "sobre Spotify"
    assert intelligence.forget_query("Esquece isso") is None
