from app.lyrics_online import (
    align_plain_lyrics,
    find_online_lyrics,
    improve_lyrics,
    parse_genius_lyrics_html,
    parse_lrc,
    song_identity,
    suggested_lyrics_sources,
)


def test_song_identity_uses_youtube_title_and_uploader() -> None:
    project = {
        "title": "Lorenzo - Freestyle Du Sale (Official Video)",
        "source_metadata": {"uploader": "Lorenzo"},
    }
    assert song_identity(project) == ("Freestyle Du Sale", "Lorenzo")


def test_parse_lrc_creates_timed_lines() -> None:
    lines = parse_lrc("[00:12.50]Première ligne\n[00:15.00]Deuxième ligne", 20)
    assert lines == [
        {"text": "Première ligne", "start": 12.5, "end": 14.95, "words": []},
        {"text": "Deuxième ligne", "start": 15.0, "end": 20.0, "words": []},
    ]


def test_plain_lyrics_keep_whisper_timing_but_correct_words() -> None:
    transcription = [{
        "text": "Je sui le gran frere",
        "start": 10.0,
        "end": 12.0,
        "words": [
            {"text": "Je", "start": 10.0, "end": 10.2},
            {"text": "sui", "start": 10.3, "end": 10.6},
            {"text": "le", "start": 10.7, "end": 10.9},
            {"text": "gran", "start": 11.0, "end": 11.3},
            {"text": "frere", "start": 11.4, "end": 12.0},
        ],
    }]
    lines, confidence = align_plain_lyrics("Je suis le grand frère", transcription)
    assert lines[0]["text"] == "Je suis le grand frère"
    assert lines[0]["start"] == 10.0
    assert lines[0]["end"] == 12.0
    assert confidence >= 0.4


def test_supplied_text_is_saved_as_matched_lyrics() -> None:
    project = {
        "title": "Test",
        "lyrics": [{
            "text": "Bonjour le monde",
            "start": 1.0,
            "end": 2.5,
            "words": [
                {"text": "Bonjour", "start": 1.0, "end": 1.5},
                {"text": "le", "start": 1.6, "end": 1.8},
                {"text": "monde", "start": 1.9, "end": 2.5},
            ],
        }],
    }
    improved = improve_lyrics(project, "Bonjour le monde")
    assert improved["lyrics_match"]["status"] == "matched"
    assert improved["lyrics_match"]["provider"] == "Texte fourni"
    assert improved["lyrics_transcribed"][0]["text"] == "Bonjour le monde"


def test_fallback_sources_target_the_song() -> None:
    sources = suggested_lyrics_sources({
        "title": "Lorenzo - Freestyle Du Sale",
        "source_metadata": {"uploader": "Lorenzo"},
    })
    assert [source["name"] for source in sources] == ["Genius", "Shazam", "Paroles.net"]
    assert all("Lorenzo" in source["url"] for source in sources)


def test_parse_genius_lyrics_html_keeps_only_lyrics() -> None:
    page = """
    <div data-lyrics-container="true">
      <div data-exclude-from-selection="true">12 Contributors</div>
      [Intro]<br/>Bonjour <a href="/annotation"><span>le monde</span></a><br/><br/>Deuxième ligne
    </div>
    <div data-lyrics-container="true">[Outro]<br/>Au revoir</div>
    """
    assert parse_genius_lyrics_html(page) == "[Intro]\nBonjour le monde\n\nDeuxième ligne\n\n[Outro]\nAu revoir"


def test_find_online_lyrics_uses_genius_as_catalog_fallback(monkeypatch) -> None:
    monkeypatch.setattr("app.lyrics_online._from_musixmatch", lambda *args: None)
    monkeypatch.setattr("app.lyrics_online._from_lrclib", lambda *args: None)
    monkeypatch.setattr(
        "app.lyrics_online._from_genius",
        lambda track, artist: {"provider": "Genius (expérimental)", "track": track, "artist": artist},
    )
    source = find_online_lyrics({
        "title": "Lorenzo - Freestyle Du Sale",
        "source_metadata": {"uploader": "Lorenzo"},
    })
    assert source == {
        "provider": "Genius (expérimental)",
        "track": "Freestyle Du Sale",
        "artist": "Lorenzo",
    }
