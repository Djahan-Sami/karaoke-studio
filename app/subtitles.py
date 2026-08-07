from __future__ import annotations

from pathlib import Path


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

        words = line.get("words") or []
        karaoke_parts: list[str] = []
        if words:
            for word in words:
                duration = max(1, round((float(word.get("end", start)) - float(word.get("start", start))) * 100))
                karaoke_parts.append(r"{\k" + str(duration) + "}" + _ass_escape(str(word.get("text", ""))) + " ")
            karaoke_text = "".join(karaoke_parts).strip()
        else:
            karaoke_text = r"{\k" + str(max(1, round((end - start) * 100))) + "}" + _ass_escape(text)
        events.append(
            f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Karaoke,,0,0,0,,{karaoke_text}"
        )

    srt_path.write_text("\n".join(srt_blocks), encoding="utf-8")
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Karaoke,Arial,52,&H00FFFFFF,&H0000D7FF,&H0010182A,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,70,70,90,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")
    return srt_path, ass_path
