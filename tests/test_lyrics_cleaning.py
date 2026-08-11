from app.lyrics_cleaning import is_known_transcription_hallucination


def test_filters_amara_credit_hallucinations() -> None:
    assert is_known_transcription_hallucination(
        "Sous-titres réalisés par la communauté d'Amara.org"
    )
    assert is_known_transcription_hallucination(
        "Sous-titres réalisés par l'Amara.org"
    )


def test_keeps_normal_song_lyrics() -> None:
    assert not is_known_transcription_hallucination(
        "Les dingues et les paumés jouent avec leurs manies"
    )
