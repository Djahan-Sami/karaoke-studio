from app.subtitles import write_subtitles


def test_writes_srt_and_karaoke_ass(tmp_path) -> None:
    lines = [
        {
            "text": "Bonjour le monde",
            "start": 1.25,
            "end": 3.5,
            "words": [
                {"text": "Bonjour", "start": 1.25, "end": 2.1},
                {"text": "le", "start": 2.1, "end": 2.4},
                {"text": "monde", "start": 2.4, "end": 3.5},
            ],
        }
    ]

    srt_path, ass_path = write_subtitles(tmp_path, lines)

    srt = srt_path.read_text(encoding="utf-8")
    ass = ass_path.read_text(encoding="utf-8-sig")
    assert "00:00:01,250 --> 00:00:03,500" in srt
    assert "Bonjour le monde" in srt
    assert r"{\kf85}Bonjour" in ass
    assert r"{\kf83}monde" in ass
    assert "Dialogue: 0,0:00:00.00,0:00:01.25,PreviewCurrent" in ass
    assert "Dialogue: 2,0:00:01.25,0:00:03.50,KaraokeCurrent" in ass
    assert "Style: KaraokeCurrent" in ass
    assert "Style: Upcoming1" in ass


def test_karaoke_ass_preserves_silence_and_previews_next_line(tmp_path) -> None:
    lines = [
        {
            "text": "Première ligne",
            "start": 3.0,
            "end": 4.5,
            "words": [
                {"text": "Première", "start": 3.25, "end": 3.9},
                {"text": "ligne", "start": 4.0, "end": 4.5},
            ],
        },
        {"text": "Deuxième ligne", "start": 5.0, "end": 7.0, "words": []},
    ]

    _, ass_path = write_subtitles(tmp_path, lines)
    ass = ass_path.read_text(encoding="utf-8-sig")

    assert r"{\k25}\h{\kf65}Première{\k10} {\kf50}ligne" in ass
    assert r"Dialogue: 1,0:00:03.00,0:00:04.50,Upcoming1,,0,0,0,,{\an5\pos(640,430)}Deuxième ligne" in ass
    assert "Dialogue: 0,0:00:04.50,0:00:05.00,PreviewCurrent" in ass
    assert r"Dialogue: 2,0:00:05.00,0:00:07.00,KaraokeCurrent,,0,0,0,,{\an5\pos(640,300)}{\kf200}Deuxième ligne" in ass


def test_karaoke_ass_shows_three_wrapped_phrases(tmp_path) -> None:
    long_text = (
        "Cette phrase est volontairement beaucoup trop longue "
        "pour tenir sur une seule ligne sans être coupée"
    )
    words = []
    cursor = 2.0
    for word in long_text.split():
        words.append({"text": word, "start": cursor, "end": cursor + 0.25})
        cursor += 0.25

    lines = [
        {"text": long_text, "start": 2.0, "end": cursor, "words": words},
        {"text": "Deuxième phrase prête", "start": cursor + 0.5, "end": cursor + 2.0, "words": []},
        {"text": "Troisième phrase visible", "start": cursor + 2.5, "end": cursor + 4.0, "words": []},
    ]

    _, ass_path = write_subtitles(tmp_path, lines)
    ass = ass_path.read_text(encoding="utf-8-sig")

    assert r"{\an5\pos(640,300)}" in ass
    assert r"{\an5\pos(640,430)}Deuxième phrase prête" in ass
    assert r"{\an5\pos(640,540)}Troisième phrase visible" in ass
    assert r"\N" in ass


def test_karaoke_ass_wraps_a_long_line_without_word_timings(tmp_path) -> None:
    long_text = (
        "Même sans timing mot à mot cette phrase reste entièrement "
        "visible grâce à un retour à la ligne automatique"
    )

    _, ass_path = write_subtitles(
        tmp_path,
        [{"text": long_text, "start": 1.0, "end": 5.0, "words": []}],
    )
    ass = ass_path.read_text(encoding="utf-8-sig")

    assert r"KaraokeCurrent,,0,0,0,,{\an5\pos(640,300)}{\kf400}Même sans timing mot à mot" in ass
    assert r"\N" in ass
