from __future__ import annotations

from pathlib import Path

from .timing import estimate_final_word_duration


CUE_LEAD_SECONDS = 2.0


def _srt_time(seconds: float) -> str:
    milliseconds = max(0, round(seconds * 1000))
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    secs, milliseconds = divmod(milliseconds, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{milliseconds:03}"


def _ass_time(seconds: float) -> str:
    centiseconds = max(0, round(seconds * 100))
    hours, centiseconds = divmod(centiseconds, 360_000)
    minutes, centiseconds = divmod(centiseconds, 6_000)
    secs, centiseconds = divmod(centiseconds, 100)
    return f"{hours}:{minutes:02}:{secs:02}.{centiseconds:02}"


def _ass_escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def _karaoke_text(line: dict, start: float, end: float) -> str:
    words = sorted(line.get("words") or [], key=lambda word: float(word.get("start", start)))
    if not words:
        duration = max(1, round((end - start) * 100))
        return r"{\kf" + str(duration) + "}" + _ass_escape(str(line.get("text", "")).strip())

    parts: list[str] = []
    cursor = start
    for index, word in enumerate(words):
        word_start = max(cursor, float(word.get("start", cursor)))
        word_end = max(word_start + 0.01, float(word.get("end", word_start + 0.1)))
        if index + 1 == len(words):
            word_end = min(word_end, word_start + estimate_final_word_duration(words))
        gap = max(0, round((word_start - cursor) * 100))
        if gap:
            parts.append(r"{\k" + str(gap) + "}" + (r"\h" if index == 0 else " "))
        elif index:
            parts.append(" ")
        duration = max(1, round((word_end - word_start) * 100))
        parts.append(r"{\kf" + str(duration) + "}" + _ass_escape(str(word.get("text", ""))))
        cursor = word_end
    return "".join(parts)


def write_subtitles(folder: Path, lines: list[dict]) -> tuple[Path, Path]:
    srt_path = folder / "lyrics.srt"
    ass_path = folder / "lyrics.ass"

    srt_blocks: list[str] = []
    events: list[str] = []
    for index, line in enumerate(lines, start=1):
        start = float(line.get("start", 0))
        end = max(start + 0.1, float(line.get("end", start + 2)))
        text = str(line.get("text", "")).strip()
        if not text:
            continue
        srt_blocks.append(
            f"{index}\n{_srt_time(start)} --> {_srt_time(end)}\n{text}\n"
        )

        slot = "A" if index % 2 else "B"
        cue_start = max(0, start - CUE_LEAD_SECONDS)
        if start - cue_start >= 0.05:
            events.append(
                f"Dialogue: 0,{_ass_time(cue_start)},{_ass_time(start)},Upcoming{slot},,0,0,0,,{_ass_escape(text)}"
            )
        karaoke_text = _karaoke_text(line, start, end)
        events.append(
            f"Dialogue: 1,{_ass_time(start)},{_ass_time(end)},Karaoke{slot},,0,0,0,,{karaoke_text}"
        )

    srt_path.write_text("\n".join(srt_blocks), encoding="utf-8")
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
WrapStyle: 2
Collisions: Normal

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: KaraokeA,Arial,48,&H005ED7FF,&H00FFFFFF,&H0010182A,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,70,70,162,1
Style: KaraokeB,Arial,48,&H005ED7FF,&H00FFFFFF,&H0010182A,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,70,70,78,1
Style: UpcomingA,Arial,44,&H00A89083,&H00A89083,&H0010182A,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,70,70,162,1
Style: UpcomingB,Arial,44,&H00A89083,&H00A89083,&H0010182A,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,70,70,78,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")
    return srt_path, ass_path
