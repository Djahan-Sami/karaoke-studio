from app.global_alignment import (
    _display_words,
    _context_groups,
    _place_unresolved_runs,
    _split_context_candidates,
    _tighten_aligned_word_boundaries,
    add_repeated_line_transcription_candidates,
    add_short_repetition_transcription_candidates,
    add_transcription_hints,
    rescue_candidates_between_anchors,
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


def test_global_selection_uses_the_natural_final_word_end_for_ordering() -> None:
    first = {
        "start": 1.0,
        "end": 5.0,
        "score": 0.8,
        "words": [
            {"text": "premier", "start": 1.0, "end": 1.4},
            {"text": "mot", "start": 1.5, "end": 5.0},
        ],
    }
    following = {
        "start": 2.5,
        "end": 3.2,
        "score": 0.8,
        "words": [{"text": "suite", "start": 2.5, "end": 3.2}],
    }
    assert select_monotonic_candidates([[first], [following]]) == [first, following]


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


def test_final_word_does_not_overlap_an_unresolved_placeholder() -> None:
    first = {
        "text": "première ligne",
        "start": 1.0,
        "end": 3.0,
        "timing_status": "reliable",
        "words": [
            {"text": "première", "start": 1.0, "end": 1.4},
            {"text": "ligne", "start": 1.5, "end": 3.0},
        ],
    }
    unresolved = {
        "text": "absente",
        "start": 3.0,
        "end": 4.0,
        "timing_status": "unreliable",
        "words": [],
    }
    following = {
        "text": "suite",
        "start": 3.8,
        "end": 4.5,
        "timing_status": "reliable",
        "words": [{"text": "suite", "start": 3.8, "end": 4.5}],
    }
    aligned = [first, unresolved, following]
    _place_unresolved_runs(aligned, [first, None, following])
    _tighten_aligned_word_boundaries(aligned)
    assert first["end"] < unresolved["start"]
    assert unresolved["end"] < following["start"]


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


def test_exact_asr_onsets_are_added_for_a_short_repeated_outro() -> None:
    candidates = [[], [], []]
    lines = [
        {"text": "Oh Madeleine", "section_index": 7, "section_repeat": 1}
        for _ in range(3)
    ]
    heard = []
    for start in (10.0, 15.0, 21.0):
        heard.extend([
            {"text": "Oh", "start": start, "end": start + 0.2, "score": 0.7},
            {"text": "Madeleine", "start": start + 0.3, "end": start + 2.5, "score": 0.6},
        ])
    supplemented = add_short_repetition_transcription_candidates(
        candidates,
        lines,
        [{"start": 10.0, "end": 24.0, "words": heard}],
    )
    assert supplemented == [0, 1, 2]
    assert [candidate["start"] for candidate in candidates[0]] == [10.0, 15.0, 21.0]
    assert candidates[0][-1]["end"] < 23.0


def test_strict_fuzzy_asr_candidate_can_rescue_a_repeated_refrain_line() -> None:
    candidates = [[], []]
    lines = [
        {"text": "Oh Madeleine qui adorait", "section_index": 2},
        {"text": "Oh Madeleine qui adorait", "section_index": 4},
    ]
    heard = [
        {"text": "Oh", "start": 12.0, "end": 12.1, "score": 0.7},
        {"text": "Madeleine", "start": 12.2, "end": 12.9, "score": 0.7},
        {"text": "qui", "start": 13.0, "end": 13.2, "score": 0.7},
        {"text": "adoré", "start": 13.3, "end": 14.0, "score": 0.7},
    ]
    supplemented = add_repeated_line_transcription_candidates(
        candidates,
        lines,
        [{"start": 12.0, "end": 14.0, "words": heard}],
        [1],
    )
    assert supplemented == [1]
    assert candidates[1][0]["source"] == "repeated-line-asr"
    assert candidates[1][0]["transcription_hint"] > 0.9


def test_fuzzy_repeated_line_can_split_one_heard_word_into_two_written_words() -> None:
    candidates = [[], []]
    lines = [
        {"text": "Oh Madeleine qui aimait tant"},
        {"text": "Oh Madeleine qui aimait tant"},
    ]
    heard = [
        {"text": "Oh", "start": 20.0, "end": 20.1, "score": 0.7},
        {"text": "Madeleine", "start": 20.2, "end": 20.9, "score": 0.7},
        {"text": "qui", "start": 21.0, "end": 21.2, "score": 0.7},
        {"text": "émettant", "start": 21.3, "end": 22.5, "score": 0.7},
    ]
    supplemented = add_repeated_line_transcription_candidates(
        candidates,
        lines,
        [{"start": 20.0, "end": 22.5, "words": heard}],
        [0],
    )
    assert supplemented == [0]
    assert [word["text"] for word in candidates[0][0]["words"]] == [
        "Oh", "Madeleine", "qui", "aimait", "tant",
    ]
    assert candidates[0][0]["transcription_hint"] > 0.84


def test_local_pass_rescues_safe_candidates_between_fixed_anchors() -> None:
    first = _candidate(10.0)
    last = _candidate(20.0)
    rescued_first = {
        **_candidate(13.0, 0.42),
        "agreement": 0.2,
    }
    rescued_second = {
        **_candidate(16.0, 0.46),
        "agreement": 0.1,
    }
    out_of_window = {
        **_candidate(25.0, 0.9),
        "agreement": 0.1,
    }
    selected, indexes = rescue_candidates_between_anchors(
        [first, None, None, last],
        [[first], [rescued_first], [rescued_second, out_of_window], [last]],
        [
            {"text": "repère", "section_index": 1, "section_repeat": 1},
            {"text": "ligne une", "section_index": 2, "section_repeat": 1},
            {"text": "ligne deux", "section_index": 2, "section_repeat": 1},
            {"text": "repère suivant", "section_index": 3, "section_repeat": 1},
        ],
    )
    assert indexes == [1, 2]
    assert [candidate["start"] if candidate else None for candidate in selected] == [
        10.0, 13.0, 16.0, 20.0,
    ]


def test_local_pass_rejects_weak_single_view_candidate() -> None:
    first = _candidate(10.0)
    last = _candidate(20.0)
    weak = {
        **_candidate(14.0, 0.5),
        "agreement": None,
        "acoustic_score": 0.5,
        "transcription_hint": 0.1,
    }
    selected, indexes = rescue_candidates_between_anchors(
        [first, None, last],
        [[first], [weak], [last]],
        [
            {"text": "repère", "section_index": 1},
            {"text": "incertaine", "section_index": 1},
            {"text": "suite", "section_index": 1},
        ],
    )
    assert selected == [first, None, last]
    assert indexes == []


def test_local_repeated_asr_rescue_trims_only_a_small_final_overlap() -> None:
    first = _candidate(10.0)
    last = _candidate(20.0)
    repeated_asr = {
        "start": 15.0,
        "end": 20.2,
        "score": 0.46,
        "transcription_hint": 0.92,
        "source": "repeated-line-asr",
        "agreement": None,
        "words": [
            {"text": "Oh", "start": 15.0, "end": 15.2},
            {"text": "Madeleine", "start": 15.3, "end": 16.0},
            {"text": "qui", "start": 16.1, "end": 16.3},
            {"text": "adorait", "start": 19.9, "end": 20.2},
        ],
    }
    selected, indexes = rescue_candidates_between_anchors(
        [first, None, last],
        [[first], [repeated_asr], [last]],
        [{"text": "avant"}, {"text": "refrain"}, {"text": "après"}],
    )
    assert indexes == [1]
    assert selected[1]["end"] == 19.97


def test_context_groups_never_cross_section_occurrences() -> None:
    groups = _context_groups([
        {"section_index": 1, "section_repeat": 1},
        {"section_index": 1, "section_repeat": 1},
        {"section_index": 1, "section_repeat": 2},
        {"section_index": 1, "section_repeat": 2},
    ])
    assert groups == [[0, 1], [2, 3]]


def test_context_candidate_is_split_back_into_its_original_lines() -> None:
    split = _split_context_candidates(
        ["Bonjour le monde", "Puis la suite"],
        [{
            "start": 1.0,
            "end": 3.0,
            "score": 0.6,
            "words": [
                {"text": "Bonjour", "start": 1.0, "end": 1.3, "score": 0.7},
                {"text": "le", "start": 1.4, "end": 1.5, "score": 0.7},
                {"text": "monde", "start": 1.6, "end": 1.9, "score": 0.7},
                {"text": "Puis", "start": 2.1, "end": 2.3, "score": 0.5},
                {"text": "la", "start": 2.4, "end": 2.5, "score": 0.5},
                {"text": "suite", "start": 2.6, "end": 3.0, "score": 0.5},
            ],
        }],
    )
    assert [candidate["start"] for candidate in (split[0][0], split[1][0])] == [1.0, 2.1]
    assert all(candidate["context_span"] == 2 for candidates in split for candidate in candidates)


def test_long_context_rejects_a_chorus_stitched_across_distant_occurrences() -> None:
    texts = ["Une ligne", "Deux lignes", "Trois lignes", "Quatre lignes"]
    words = []
    for index, text in enumerate(texts):
        for offset, word in enumerate(text.split()):
            start = index * 30 + offset * 0.2
            words.append({"text": word, "start": start, "end": start + 0.1, "score": 0.8})
    split = _split_context_candidates(texts, [{
        "start": words[0]["start"],
        "end": words[-1]["end"],
        "score": 0.8,
        "words": words,
    }])
    assert split == [[], [], [], []]
