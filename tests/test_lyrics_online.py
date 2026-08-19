from app.lyrics_online import (
    _adapt_numeric_variants,
    _plain_lines,
    expand_lyrics_structure,
    align_plain_lyrics,
    find_online_lyrics,
    improve_lyrics,
    parse_genius_lyrics_html,
    parse_paroles_net_html,
    parse_lrc,
    song_identity,
    suggested_lyrics_sources,
)


def test_caption_context_adapts_a_live_numeric_variant() -> None:
    captions = [{
        "words": [
            {"text": "bientôt"},
            {"text": "21"},
            {"text": "ans"},
            {"text": "mais"},
            {"text": "toi"},
        ],
    }]
    text, changes = _adapt_numeric_variants(
        "Tu as bientôt 47 ans mais toi tu chantes",
        captions,
    )
    assert text == "Tu as bientôt 21 ans mais toi tu chantes"
    assert changes[0]["from"] == "47"
    assert changes[0]["to"] == "21"


def test_song_identity_uses_youtube_title_and_uploader() -> None:
    project = {
        "title": "Lorenzo - Freestyle Du Sale (Official Video)",
        "source_metadata": {"uploader": "Lorenzo"},
    }
    assert song_identity(project) == ("Freestyle Du Sale", "Lorenzo")


def test_manual_song_identity_overrides_incorrect_youtube_metadata() -> None:
    project = {
        "title": "Titre trompeur de la vidéo",
        "lyrics_identity": {
            "track": "La câge",
            "artist": "Hugo TSR",
            "source": "manual",
        },
        "source_metadata": {
            "artist": "Mauvais artiste",
            "uploader": "chambrefroideprod",
        },
    }
    assert song_identity(project) == ("La câge", "Hugo TSR")


def test_catalog_matching_tolerates_accents_symbols_and_small_typos(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.lyrics_online._request_json",
        lambda *_args, **_kwargs: [{
            "trackName": "La cage",
            "artistName": "Hugo TSR",
            "duration": 200,
            "plainLyrics": "Une ligne de paroles assez longue pour constituer un résultat utilisable",
        }],
    )
    from app.lyrics_online import _from_lrclib

    result = _from_lrclib("La câge!", "Huggo T.S.R", 200)
    assert result is not None
    assert result["track"] == "La cage"
    assert result["artist"] == "Hugo TSR"


def test_song_identity_extracts_artist_and_track_from_radio_session() -> None:
    project = {
        "title": 'La Session France Info : Stupeflip "Gaelle"',
        "source_metadata": {"uploader": "Nfurter"},
    }
    assert song_identity(project) == ("Gaelle", "Stupeflip")


def test_song_identity_removes_catalog_version_suffixes() -> None:
    project = {
        "title": "Les dingues et les paumés (Remastered 2018)",
        "source_metadata": {"uploader": "Hubert-Félix Thiéfaine"},
    }
    assert song_identity(project) == (
        "Les dingues et les paumés",
        "Hubert-Félix Thiéfaine",
    )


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


def test_plain_lyrics_drop_genius_recommendations() -> None:
    text = """Première ligne
You might also like
Titre 1
Artiste 1
Titre 2
Artiste 2
Titre 3
Artiste 3
Deuxième ligne"""
    assert _plain_lines(text) == ["Première ligne", "Deuxième ligne"]


def test_explicit_chorus_x2_is_expanded_before_alignment() -> None:
    lines, structure = expand_lyrics_structure("""[Couplet 1]
Une ligne
[Refrain x2]
Le refrain commence
Le refrain continue
[Couplet 2]
La suite""")
    assert lines == [
        "Une ligne",
        "Le refrain commence",
        "Le refrain continue",
        "Le refrain commence",
        "Le refrain continue",
        "La suite",
    ]
    assert structure["expanded_repetition_count"] == 2
    assert structure["repetitions"] == [{
        "type": "section",
        "label": "Refrain",
        "repeat_count": 2,
        "line_count": 2,
    }]


def test_repeated_section_labels_keep_distinct_song_occurrences() -> None:
    lines, structure = expand_lyrics_structure("""[Refrain]
Premier refrain
[Couplet 1]
Le couplet
[Refrain]
Dernier refrain""")
    assert lines == ["Premier refrain", "Le couplet", "Dernier refrain"]
    assert [section["index"] for section in structure["sections"]] == [1, 2, 3]
    assert [section["occurrence"] for section in structure["sections"]] == [1, 1, 2]


def test_standalone_bis_repeats_the_current_section() -> None:
    lines, structure = expand_lyrics_structure("""Refrain
Encore une fois
Puis une autre
(bis)""")
    assert lines == ["Encore une fois", "Puis une autre", "Encore une fois", "Puis une autre"]
    assert structure["expanded_repetition_count"] == 2


def test_common_repeat_notations_are_understood() -> None:
    assert _plain_lines("Refrain (x2)\nEncore") == ["Encore", "Encore"]
    assert _plain_lines("[Chorus 3x]\nAgain") == ["Again", "Again", "Again"]
    assert _plain_lines("La même phrase (2 fois)") == ["La même phrase", "La même phrase"]


def test_inline_x3_repeats_only_its_lyric_line() -> None:
    lines, structure = expand_lyrics_structure("La la la (x3)")
    assert lines == ["La la la", "La la la", "La la la"]
    assert structure["expanded_repetition_count"] == 2


def test_expanded_refrain_occurrences_are_sent_to_acoustic_alignment(monkeypatch) -> None:
    project = {
        "id": "repeated-chorus",
        "title": "Titre",
        "language": "fr",
        "audio": {"duration": 30},
        "files": {"vocals": "vocals.wav"},
        "lyrics": [],
    }
    captured: list[dict] = []

    def fake_alignment(lines, *_args):
        captured.extend(lines)
        aligned = []
        for index, line in enumerate(lines):
            start = 2.0 + index * 5
            aligned.append({
                **line,
                "start": start,
                "end": start + 1,
                "words": [{"text": "Encore", "start": start, "end": start + 1, "score": 0.9}],
                "timing_status": "reliable",
                "timing_issues": [],
            })
        return aligned, {
            "status": "aligned", "engine": "global-ctc", "aligned_lines": len(lines),
            "total_lines": len(lines), "skipped_lines": [], "acoustic_score": 0.9,
        }

    monkeypatch.setattr("app.global_alignment.global_force_align_lyrics", fake_alignment)
    improved = improve_lyrics(project, "[Refrain x2]\nEncore")
    assert [line["text"] for line in captured] == ["Encore", "Encore"]
    assert [line["section_repeat"] for line in captured] == [1, 2]
    assert [line["section_index"] for line in captured] == [1, 1]
    assert [line["section_occurrence"] for line in captured] == [1, 1]
    assert improved["lyrics_structure"]["expanded_repetition_count"] == 1
    assert "répétée" in improved["lyrics_match"]["message"]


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


def test_global_alignment_applies_partial_result_and_marks_missing_lines(monkeypatch) -> None:
    original = [{
        "text": "Transcription actuelle",
        "start": 1.0,
        "end": 2.0,
        "words": [{"text": "Transcription", "start": 1.0, "end": 2.0, "score": 0.8}],
    }]
    project = {
        "id": "test-project",
        "title": "Version live",
        "language": "fr",
        "audio": {"duration": 20},
        "files": {"vocals": "vocals.wav", "source": "source.wav"},
        "lyrics": original,
        "lyrics_transcribed": original,
    }
    monkeypatch.setattr(
        "app.global_alignment.global_force_align_lyrics",
        lambda *args: ([{
            "text": "Paroles exactes",
            "start": 1.0,
            "end": 2.0,
            "words": [],
            "timing_status": "unreliable",
        }], {
            "status": "review",
            "aligned_lines": 0,
            "total_lines": 1,
            "skipped_lines": [0],
        }),
    )
    improved = improve_lyrics(project, "Paroles exactes")
    assert improved["lyrics"][0]["text"] == "Paroles exactes"
    assert improved["lyrics"][0]["timing_status"] == "unreliable"
    assert improved["lyrics_match"]["status"] == "review"
    assert improved["lyrics_match"]["applied"] is True
    assert improved["lyrics_alignment_review"]["unmatched_lines"] == ["Paroles exactes"]


def test_global_alignment_applies_complete_result(monkeypatch) -> None:
    original = [{
        "text": "Texte faux",
        "start": 1.0,
        "end": 2.0,
        "words": [{"text": "faux", "start": 1.0, "end": 2.0, "score": 0.8}],
    }]
    aligned = [{
        "text": "Texte fiable",
        "start": 3.0,
        "end": 4.0,
        "words": [
            {"text": "Texte", "start": 3.0, "end": 3.4, "score": 0.8},
            {"text": "fiable", "start": 3.5, "end": 4.0, "score": 0.8},
        ],
        "timing_status": "reliable",
        "timing_issues": [],
    }]
    project = {
        "id": "test-project",
        "title": "Studio",
        "language": "fr",
        "audio": {"duration": 20},
        "files": {"vocals": "vocals.wav", "source": "source.wav"},
        "lyrics": original,
        "lyrics_transcribed": original,
        "lyrics_alignment_review": {"unmatched_lines": ["Ancien signalement"]},
    }
    monkeypatch.setattr(
        "app.global_alignment.global_force_align_lyrics",
        lambda *args: (aligned, {
            "status": "aligned",
            "aligned_lines": 1,
            "total_lines": 1,
            "skipped_lines": [],
            "acoustic_score": 0.8,
        }),
    )
    improved = improve_lyrics(project, "Texte fiable")
    assert improved["lyrics"][0]["text"] == "Texte fiable"
    assert improved["lyrics_match"]["status"] == "matched"
    assert improved["lyrics_match"]["applied"] is True
    assert improved["lyrics_match"]["provider"] == "Texte fourni"
    assert "lyrics_alignment_review" not in improved


def test_fallback_sources_target_the_song() -> None:
    sources = suggested_lyrics_sources({
        "title": "Lorenzo - Freestyle Du Sale",
        "source_metadata": {"uploader": "Lorenzo"},
    })
    assert [source["name"] for source in sources] == ["Genius", "Paroles.net"]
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


def test_parse_paroles_net_html_ignores_ads_and_headings() -> None:
    page = """
    <article class="lyrics">
      <h2>Paroles de la chanson</h2>
      <div>Première ligne<br>Deuxième ligne<br></div>
      <div class="ad"><script>publicité</script></div>
      <div>Troisième ligne<br></div>
    </article>
    """
    assert parse_paroles_net_html(page) == "Première ligne\nDeuxième ligne\nTroisième ligne"


def test_find_online_lyrics_uses_genius_as_catalog_fallback(monkeypatch) -> None:
    monkeypatch.setattr("app.lyrics_online._from_lrclib", lambda *args: None)
    monkeypatch.setattr("app.lyrics_online._from_paroles_net", lambda *args: None)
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
        "version_similarity": 0.0,
    }


def test_find_online_lyrics_prefers_the_version_heard_in_audio(monkeypatch) -> None:
    alternate = {
        "provider": "Alternative",
        "track": "Titre",
        "artist": "Artiste",
        "kind": "plain",
        "text": "un refrain entièrement différent",
        "catalog_score": 1.0,
    }
    recording = {
        "provider": "Version enregistrée",
        "track": "Titre",
        "artist": "Artiste",
        "kind": "plain",
        "text": "bonjour le monde voici le refrain entendu",
        "catalog_score": 0.9,
    }
    monkeypatch.setattr("app.lyrics_online._from_lrclib", lambda *args: None)
    monkeypatch.setattr("app.lyrics_online._from_paroles_net", lambda *args: recording)
    monkeypatch.setattr("app.lyrics_online._from_genius", lambda *args: alternate)
    source = find_online_lyrics({
        "title": "Artiste - Titre",
        "source_metadata": {"uploader": "Artiste"},
        "lyrics_transcribed": [{
            "text": "bonjour le monde voici le refrain entendu",
            "words": [{"text": word} for word in "bonjour le monde voici le refrain entendu".split()],
        }],
    })
    assert source["provider"] == "Version enregistrée"
    assert source["version_similarity"] == 1.0


def test_find_online_lyrics_uses_synced_lrclib_without_acoustic_alignment(monkeypatch) -> None:
    synced = {
        "provider": "LRCLIB",
        "track": "Titre",
        "artist": "Artiste",
        "kind": "synced",
        "text": "[00:01.00]Bonjour",
        "catalog_score": 0.95,
    }
    monkeypatch.setattr("app.lyrics_online._from_lrclib", lambda *args: synced)
    monkeypatch.setattr(
        "app.lyrics_online._from_paroles_net",
        lambda *args: (_ for _ in ()).throw(AssertionError("Paroles.net ne doit pas être appelé")),
    )
    monkeypatch.setattr(
        "app.lyrics_online._from_genius",
        lambda *args: (_ for _ in ()).throw(AssertionError("Genius ne doit pas être appelé")),
    )

    source = find_online_lyrics({
        "title": "Artiste - Titre",
        "source_metadata": {"uploader": "Artiste", "duration": 120},
    })

    assert source["provider"] == "LRCLIB"
    assert source["kind"] == "synced"


def test_synced_lrclib_is_retimed_against_the_imported_audio(monkeypatch) -> None:
    project = {
        "id": "remix",
        "title": "Titre",
        "language": "fr",
        "audio": {"duration": 120},
        "files": {"vocals": "vocals.wav", "source": "source.m4a"},
        "lyrics": [],
        "source_metadata": {"artist": "Artiste", "track": "Titre"},
    }
    monkeypatch.setattr("app.lyrics_online.find_online_lyrics", lambda _project: {
        "provider": "LRCLIB",
        "track": "Titre",
        "artist": "Artiste",
        "kind": "synced",
        "text": "[00:01.00]Bonjour le monde",
        "catalog_score": 0.95,
    })
    calls = []

    def fake_alignment(lines, audio_paths, language, transcription):
        calls.append((lines, audio_paths, language, transcription))
        return ([{
            "text": "Bonjour le monde",
            "start": 8.0,
            "end": 9.0,
            "words": [
                {"text": "Bonjour", "start": 8.0, "end": 8.4, "score": 0.9},
                {"text": "le", "start": 8.45, "end": 8.6, "score": 0.9},
                {"text": "monde", "start": 8.65, "end": 9.0, "score": 0.9},
            ],
            "timing_status": "reliable",
            "timing_issues": [],
        }], {
            "status": "aligned", "engine": "global-ctc", "aligned_lines": 1,
            "total_lines": 1, "skipped_lines": [], "acoustic_score": 0.9,
        })

    monkeypatch.setattr("app.global_alignment.global_force_align_lyrics", fake_alignment)
    improved = improve_lyrics(project)

    assert calls
    assert improved["lyrics"][0]["start"] == 8.0
    assert improved["lyrics_match"]["alignment"]["engine"] == "global-ctc"
    assert improved["lyrics_match"]["status"] == "matched"


def test_plain_lyrics_can_be_acoustically_aligned_without_transcription(monkeypatch) -> None:
    project = {
        "id": "no-asr",
        "title": "Titre",
        "language": "fr",
        "audio": {"duration": 20},
        "files": {"vocals": "vocals.wav"},
        "lyrics": [],
    }
    monkeypatch.setattr(
        "app.global_alignment.global_force_align_lyrics",
        lambda lines, *_args: ([{
            **lines[0],
            "start": 4.0,
            "end": 5.0,
            "words": [{"text": "Bonjour", "start": 4.0, "end": 5.0, "score": 0.9}],
            "timing_status": "reliable",
            "timing_issues": [],
        }], {
            "status": "aligned", "engine": "global-ctc", "aligned_lines": 1,
            "total_lines": 1, "skipped_lines": [], "acoustic_score": 0.9,
        }),
    )
    improved = improve_lyrics(project, "Bonjour")
    assert improved["lyrics"][0]["start"] == 4.0
    assert improved["lyrics_match"]["status"] == "matched"
