import pytest

from app.timing import estimate_final_word_duration, tighten_final_word_timings


def test_final_word_uses_local_speech_rate_instead_of_following_silence() -> None:
    words = [
        {"text": "bonjour", "start": 1.0, "end": 1.4},
        {"text": "le", "start": 1.5, "end": 1.7},
        {"text": "monde", "start": 1.8, "end": 4.3},
    ]
    duration = estimate_final_word_duration(words)
    assert 0.28 <= duration <= 1.4
    assert tighten_final_word_timings([{"start": 1.0, "end": 4.3, "words": words}]) is True
    assert words[-1]["end"] - words[-1]["start"] == pytest.approx(duration)


def test_accurate_short_final_word_is_not_extended() -> None:
    words = [
        {"text": "une", "start": 1.0, "end": 1.2},
        {"text": "fin", "start": 1.3, "end": 1.55},
    ]
    assert tighten_final_word_timings([{"start": 1.0, "end": 2.0, "words": words}]) is False
    assert words[-1]["end"] == 1.55


def test_final_word_and_line_never_cross_the_next_line() -> None:
    lines = [
        {
            "start": 1.0,
            "end": 5.0,
            "words": [
                {"text": "premier", "start": 1.0, "end": 1.3},
                {"text": "mot", "start": 1.4, "end": 4.8},
            ],
        },
        {
            "start": 1.9,
            "end": 2.5,
            "words": [{"text": "suite", "start": 1.9, "end": 2.3}],
        },
    ]
    assert tighten_final_word_timings(lines) is True
    assert lines[0]["words"][-1]["end"] <= 1.87
    assert lines[0]["end"] <= 1.87
