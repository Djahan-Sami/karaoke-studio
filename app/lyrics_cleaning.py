from __future__ import annotations

import re
import unicodedata


KNOWN_TRANSCRIPTION_HALLUCINATIONS = (
    "soustitresrealisesparlacommunautedamaraorg",
    "soustitresrealisesparamaraorg",
    "subtitlesbytheamaraorgcommunity",
)


def normalized_transcription_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return re.sub(
        r"[^a-z0-9]+",
        "",
        "".join(character for character in decomposed if not unicodedata.combining(character)),
    )


def is_known_transcription_hallucination(text: str) -> bool:
    normalized = normalized_transcription_text(text)
    return any(pattern in normalized for pattern in KNOWN_TRANSCRIPTION_HALLUCINATIONS) or (
        "amaraorg" in normalized
        and (normalized.startswith("soustitres") or normalized.startswith("subtitles"))
    )
