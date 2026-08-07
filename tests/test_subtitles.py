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
    assert r"{\k85}Bonjour" in ass
    assert "Style: Karaoke" in ass
