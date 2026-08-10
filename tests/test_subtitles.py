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
    assert "Dialogue: 0,0:00:00.00,0:00:01.25,UpcomingA" in ass
    assert "Dialogue: 1,0:00:01.25,0:00:03.50,KaraokeA" in ass
    assert "Style: KaraokeA" in ass
    assert "Style: UpcomingA" in ass


def test_karaoke_ass_preserves_silence_and_alternates_lines(tmp_path) -> None:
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
    assert "Dialogue: 0,0:00:03.00,0:00:05.00,UpcomingB" in ass
    assert r"Dialogue: 1,0:00:05.00,0:00:07.00,KaraokeB,,0,0,0,,{\kf200}Deuxième ligne" in ass
