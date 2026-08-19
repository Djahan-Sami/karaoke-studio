from types import SimpleNamespace

from app.qwen_alignment import _items_to_segment, chunk_plan


def test_chunk_plan_covers_all_lines_without_exceeding_qwen_limit():
    lines = [
        {"text": f"Phrase {index}", "start": index * 18.0, "end": index * 18.0 + 4.0}
        for index in range(12)
    ]

    groups = chunk_plan(lines, duration=220.0, max_seconds=80.0, padding=8.0)

    assert groups[0]["first_line"] == 0
    assert groups[-1]["last_line"] == len(lines) - 1
    assert all(group["end"] - group["start"] <= 80.0 for group in groups)
    covered = [
        index
        for group in groups
        for index in range(group["first_line"], group["last_line"] + 1)
    ]
    assert covered == list(range(len(lines)))


def test_qwen_items_are_shifted_back_to_the_full_song_timeline():
    items = [
        SimpleNamespace(text="Bonjour", start_time=1.2, end_time=1.8),
        SimpleNamespace(text="le", start_time=1.9, end_time=2.1),
        SimpleNamespace(text="monde", start_time=2.2, end_time=2.8),
    ]

    segment = _items_to_segment(items, "Bonjour le monde", offset=40.0, crop_duration=20.0)

    assert segment is not None
    assert segment["start"] == 41.2
    assert segment["end"] == 42.8
    assert [word["text"] for word in segment["words"]] == ["Bonjour", "le", "monde"]


def test_qwen_items_are_rejected_when_the_returned_text_does_not_match():
    items = [
        SimpleNamespace(text="Complètement", start_time=1.0, end_time=1.5),
        SimpleNamespace(text="autre", start_time=1.6, end_time=1.9),
        SimpleNamespace(text="chose", start_time=2.0, end_time=2.5),
    ]

    assert _items_to_segment(items, "Bonjour le monde", 0.0, 10.0) is None
