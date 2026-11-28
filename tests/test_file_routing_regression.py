from unittest.mock import Mock


def test_file_command_is_consumed_locally_before_spotify(monkeypatch):
    import automacoes
    local = Mock(return_value="Pesquisa local concluída")
    spotify = Mock(side_effect=AssertionError("arquivo foi roteado para Spotify"))
    monkeypatch.setattr(automacoes, "executar_comando_local", local)
    monkeypatch.setattr(automacoes, "pesquisar_spotify", spotify)

    result = automacoes.executar_comando("Pesquise Primary key.txt no pendrive")
    assert result == "Pesquisa local concluída"
    local.assert_called_once()
    spotify.assert_not_called()


def test_spotify_search_still_reaches_spotify_handler(monkeypatch):
    import automacoes
    monkeypatch.setattr(automacoes, "executar_comando_local", Mock(return_value=None))
    spotify = Mock(return_value="Pesquisa Spotify")
    monkeypatch.setattr(automacoes, "pesquisar_spotify", spotify)

    result = automacoes.executar_comando("Pesquise por tesuy funk no Spotify")
    assert result == "Pesquisa Spotify"
    spotify.assert_called_once_with("tesuy funk")
