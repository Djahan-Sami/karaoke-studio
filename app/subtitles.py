from __future__ import annotations

import textwrap
from pathlib import Path

from .timing import estimate_final_word_duration


CUE_LEAD_SECONDS = 2.0
MAX_VIDEO_LINE_CHARS = 44
CURRENT_POSITION = r"{\an5\pos(640,300)}"
NEXT_POSITION = r"{\an5\pos(640,430)}"
LATER_POSITION = r"{\an5\pos(640,540)}"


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


def _wrapped_ass_text(text: str) -> str:
    lines = textwrap.wrap(
        text.strip(),
        width=MAX_VIDEO_LINE_CHARS,
        break_long_words=False,
        break_on_hyphens=False,
    ) or [""]
    return r"\N".join(_ass_escape(line) for line in lines)


def _karaoke_text(line: dict, start: float, end: float) -> str:
    words = sorted(line.get("words") or [], key=lambda word: float(word.get("start", start)))
    if not words:
        duration = max(1, round((end - start) * 100))
        return r"{\kf" + str(duration) + "}" + _wrapped_ass_text(str(line.get("text", "")))

    parts: list[str] = []
    cursor = start
    current_line_chars = 0
    for index, word in enumerate(words):
        word_text = str(word.get("text", ""))
        separator = ""
        required = len(word_text) + (1 if current_line_chars else 0)
        if current_line_chars and current_line_chars + required > MAX_VIDEO_LINE_CHARS:
            separator = r"\N"
            current_line_chars = len(word_text)
        elif current_line_chars:
            separator = " "
            current_line_chars += required
        else:
            current_line_chars = len(word_text)
        word_start = max(cursor, float(word.get("start", cursor)))
        word_end = max(word_start + 0.01, float(word.get("end", word_start + 0.1)))
        if index + 1 == len(words):
            word_end = min(word_end, word_start + estimate_final_word_duration(words))
        gap = max(0, round((word_start - cursor) * 100))
        if gap:
            parts.append(r"{\k" + str(gap) + "}" + (r"\h" if index == 0 else separator))
        elif index:
            parts.append(separator)
        duration = max(1, round((word_end - word_start) * 100))
        parts.append(r"{\kf" + str(duration) + "}" + _ass_escape(word_text))
        cursor = word_end
    return "".join(parts)


def write_subtitles(folder: Path, lines: list[dict]) -> tuple[Path, Path]:
    srt_path = folder / "lyrics.srt"
    ass_path = folder / "lyrics.ass"

    srt_blocks: list[str] = []
    events: list[str] = []
    cues = [line for line in lines if str(line.get("text", "")).strip()]
    for cue_index, line in enumerate(cues):
        index = cue_index + 1
        start = float(line.get("start", 0))
        end = max(start + 0.1, float(line.get("end", start + 2)))
        text = str(line.get("text", "")).strip()
        srt_blocks.append(
            f"{index}\n{_srt_time(start)} --> {_srt_time(end)}\n{text}\n"
        )

        cue_start = max(0, start - CUE_LEAD_SECONDS)
        previous_end = (
            float(cues[cue_index - 1].get("end", 0))
            if cue_index > 0
            else 0
        )
        preview_start = max(cue_start, previous_end)
        wrapped_text = _wrapped_ass_text(text)
        if start - preview_start >= 0.05:
            events.append(
                f"Dialogue: 0,{_ass_time(preview_start)},{_ass_time(start)},PreviewCurrent,,0,0,0,,{CURRENT_POSITION}{wrapped_text}"
            )
        karaoke_text = _karaoke_text(line, start, end)
        events.append(
            f"Dialogue: 2,{_ass_time(start)},{_ass_time(end)},KaraokeCurrent,,0,0,0,,{CURRENT_POSITION}{karaoke_text}"
        )
        for offset, (style, position) in enumerate(
            (("Upcoming1", NEXT_POSITION), ("Upcoming2", LATER_POSITION)),
            start=1,
        ):
            if cue_index + offset >= len(cues):
                continue
            upcoming = str(cues[cue_index + offset].get("text", "")).strip()
            events.append(
                f"Dialogue: 1,{_ass_time(start)},{_ass_time(end)},{style},,0,0,0,,{position}{_wrapped_ass_text(upcoming)}"
            )

    srt_path.write_text("\n".join(srt_blocks), encoding="utf-8")
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
WrapStyle: 0
Collisions: Normal

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: KaraokeCurrent,Arial,50,&H005ED7FF,&H00FFFFFF,&H0010182A,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,5,100,100,0,1
Style: PreviewCurrent,Arial,50,&H00A89083,&H00A89083,&H0010182A,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,5,100,100,0,1
Style: Upcoming1,Arial,40,&H00B6ADA7,&H00B6ADA7,&H0010182A,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,5,120,120,0,1
Style: Upcoming2,Arial,34,&H008E8783,&H008E8783,&H0010182A,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,5,140,140,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")
    return srt_path, ass_path
