from app.global_alignment import add_transcription_hints, select_monotonic_candidates


def _candidate(start: float, score: float = 0.7) -> dict:
    return {"start": start, "end": start + 1, "score": score, "words": []}


def test_global_selection_keeps_repeated_choruses_in_order() -> None:
    candidates = [
        [_candidate(10), _candidate(50)],
        [_candidate(20), _candidate(60)],
        [_candidate(10), _candidate(50)],
        [_candidate(20), _candidate(60)],
    ]
    selected = select_monotonic_candidates(candidates)
    assert [item["start"] for item in selected if item] == [10, 20, 50, 60]


def test_global_selection_can_skip_an_absent_line() -> None:
    candidates = [
        [_candidate(10)],
        [_candidate(5, 0.1)],
        [_candidate(20)],
    ]
    selected = select_monotonic_candidates(candidates)
    assert selected[0]["start"] == 10
    assert selected[1] is None
    assert selected[2]["start"] == 20


def test_transcription_is_only_used_as_a_candidate_hint() -> None:
    candidates = [[{"start": 10.0, "end": 11.0, "score": 0.4, "words": []}]]
    lines = [{"text": "Bonjour le monde"}]
    transcription = [{
        "start": 10.0,
        "end": 11.0,
        "text": "Bon jour le monde",
        "words": [
            {"text": "Bonjour", "start": 10.0, "end": 10.4},
            {"text": "le", "start": 10.5, "end": 10.6},
            {"text": "monde", "start": 10.7, "end": 11.0},
        ],
    }]
    add_transcription_hints(candidates, lines, transcription)
    assert candidates[0][0]["transcription_hint"] > 0.9
    assert candidates[0][0]["score"] > 0.5
    assert lines[0]["text"] == "Bonjour le monde"
