from app.global_alignment import (
    _display_words,
    _place_unresolved_runs,
    _tighten_aligned_word_boundaries,
    add_transcription_hints,
    select_monotonic_candidates,
)


def _candidate(start: float, score: float = 0.7) -> dict:
    return {"start": start, "end": start + 1, "score": score, "words": []}


def test_punctuation_only_token_is_not_treated_as_a_sung_word() -> None:
    assert _display_words("Oh Gaelle ! Je viens") == ["Oh", "Gaelle", "Je", "viens"]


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


def test_global_selection_rejects_overlapping_lines() -> None:
    first = {"start": 10.0, "end": 15.0, "score": 0.8, "words": []}
    overlapping = {"start": 12.0, "end": 13.0, "score": 0.95, "words": []}
    following = {"start": 16.0, "end": 17.0, "score": 0.8, "words": []}
    selected = select_monotonic_candidates([[first], [overlapping], [following]])
    assert not (selected[0] is not None and selected[1] is not None)
    assert selected[2] == following


def test_unresolved_line_never_keeps_a_stale_out_of_order_timing() -> None:
    first = {"text": "première", "start": 1.0, "end": 2.0, "words": []}
    unresolved = {"text": "absente", "start": 50.0, "end": 54.0, "words": [{"text": "absente"}]}
    following = {"text": "suivante", "start": 6.0, "end": 7.0, "words": []}
    aligned = [first, unresolved, following]
    _place_unresolved_runs(aligned, [first, None, following])
    assert 2.0 < unresolved["start"] < unresolved["end"] < 6.0
    assert unresolved["words"] == []


def test_final_word_is_capped_before_the_next_line() -> None:
    lines = [
        {
            "text": "mot très long",
            "start": 1.0,
            "end": 5.0,
            "timing_status": "reliable",
            "words": [
                {"text": "mot", "start": 1.0, "end": 1.3},
                {"text": "long", "start": 1.4, "end": 4.8},
            ],
        },
        {
            "text": "suite",
            "start": 1.9,
            "end": 2.5,
            "timing_status": "reliable",
            "words": [{"text": "suite", "start": 1.9, "end": 2.3}],
        },
    ]
    _tighten_aligned_word_boundaries(lines)
    assert lines[0]["words"][-1]["end"] <= 1.87
    assert lines[0]["end"] <= 1.87


def test_coarse_transcription_cannot_outvote_good_acoustic_evidence() -> None:
    candidate = _candidate(80.0, 0.45)
    selected = select_monotonic_candidates(
        [[candidate]],
        coarse_lines=[{"start": 5.0, "end": 6.0}],
    )
    assert selected == [candidate]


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
