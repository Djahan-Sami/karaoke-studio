from __future__ import annotations

import json
import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .settings import musixmatch_api_key


USER_AGENT = "KaraokeStudio/0.1.0 (local lyrics matching)"
LRC_TIMESTAMP = re.compile(r"\[(\d{1,3}):(\d{2}(?:\.\d{1,3})?)\]")
SECTION_LINE = re.compile(r"^\s*\[[^]]+]\s*$")
TITLE_NOISE = re.compile(
    r"\s*[\[(](?:official|officiel|lyrics?|paroles|audio|video|clip|visuali[sz]er).*?[\])]\s*",
    re.IGNORECASE,
)


def _normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(character for character in decomposed if character.isalnum())


def _tokens(text: str) -> list[str]:
    return [part for part in re.findall(r"[^\s]+", text) if _normalize(part)]


def song_identity(project: dict[str, Any]) -> tuple[str, str]:
    metadata = project.get("source_metadata") or {}
    artist = str(metadata.get("artist") or metadata.get("uploader") or "").strip()
    track = str(metadata.get("track") or project.get("title") or metadata.get("title") or "").strip()
    artist = re.sub(r"\s+-\s+Topic$", "", artist, flags=re.IGNORECASE).strip()
    track = TITLE_NOISE.sub(" ", track).strip(" -–—")

    for separator in (" - ", " – ", " — "):
        if separator in track:
            possible_artist, possible_track = track.split(separator, 1)
            if not artist or _normalize(possible_artist) in _normalize(artist) or _normalize(artist) in _normalize(possible_artist):
                artist, track = possible_artist.strip(), possible_track.strip()
            break
    return track, artist


def _request_json(url: str, parameters: dict[str, Any]) -> Any:
    query = urlencode({key: value for key, value in parameters.items() if value not in (None, "")})
    request = Request(f"{url}?{query}", headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urlopen(request, timeout=12) as response:
            return json.load(response)
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError):
        return None


def _candidate_score(candidate: dict[str, Any], track: str, artist: str, duration: float) -> float:
    title_score = SequenceMatcher(None, _normalize(track), _normalize(str(candidate.get("trackName") or ""))).ratio()
    artist_score = SequenceMatcher(None, _normalize(artist), _normalize(str(candidate.get("artistName") or ""))).ratio()
    remote_duration = float(candidate.get("duration") or 0)
    duration_score = max(0.0, 1.0 - abs(remote_duration - duration) / 15) if duration and remote_duration else 0.5
    return title_score * 0.58 + artist_score * 0.27 + duration_score * 0.15


def _from_lrclib(track: str, artist: str, duration: float) -> dict[str, Any] | None:
    results = _request_json(
        "https://lrclib.net/api/search",
        {"track_name": track, "artist_name": artist},
    )
    if not isinstance(results, list) or not results:
        results = _request_json("https://lrclib.net/api/search", {"q": f"{artist} {track}"})
    if not isinstance(results, list) or not results:
        return None
    ranked = sorted(results, key=lambda item: _candidate_score(item, track, artist, duration), reverse=True)
    candidate = ranked[0]
    score = _candidate_score(candidate, track, artist, duration)
    if score < 0.67:
        return None
    synced = candidate.get("syncedLyrics")
    plain = candidate.get("plainLyrics")
    if not synced and not plain:
        return None
    return {
        "provider": "LRCLIB",
        "track": candidate.get("trackName") or track,
        "artist": candidate.get("artistName") or artist,
        "kind": "synced" if synced else "plain",
        "text": synced or plain,
        "catalog_score": round(score, 3),
        "attribution": "Paroles fournies par LRCLIB",
    }


def _musixmatch_body(endpoint: str, parameters: dict[str, Any], api_key: str) -> dict[str, Any] | None:
    data = _request_json(
        f"https://api.musixmatch.com/ws/1.1/{endpoint}",
        {**parameters, "apikey": api_key},
    )
    if not isinstance(data, dict):
        return None
    message = data.get("message") or {}
    if int((message.get("header") or {}).get("status_code") or 0) != 200:
        return None
    body = message.get("body")
    return body if isinstance(body, dict) else None


def _from_musixmatch(track: str, artist: str, duration: float) -> dict[str, Any] | None:
    api_key = musixmatch_api_key()
    if not api_key:
        return None
    common = {"q_track": track, "q_artist": artist}
    subtitle_body = _musixmatch_body(
        "matcher.subtitle.get",
        {
            **common,
            "subtitle_format": "lrc",
            "f_subtitle_length": round(duration) if duration else None,
            "f_subtitle_length_max_deviation": 6,
        },
        api_key,
    )
    subtitle = (subtitle_body or {}).get("subtitle") or {}
    if subtitle.get("subtitle_body"):
        return {
            "provider": "Musixmatch",
            "track": track,
            "artist": artist,
            "kind": "synced",
            "text": subtitle["subtitle_body"],
            "catalog_score": 1.0,
            "attribution": subtitle.get("subtitle_copyright") or "Paroles fournies par Musixmatch",
        }

    lyrics_body = _musixmatch_body("matcher.lyrics.get", common, api_key)
    lyrics = (lyrics_body or {}).get("lyrics") or {}
    text = str(lyrics.get("lyrics_body") or "").split("*******", 1)[0].strip()
    if not text:
        return None
    return {
        "provider": "Musixmatch",
        "track": track,
        "artist": artist,
        "kind": "plain",
        "text": text,
        "catalog_score": 1.0,
        "attribution": lyrics.get("lyrics_copyright") or "Paroles fournies par Musixmatch",
    }


def find_online_lyrics(project: dict[str, Any]) -> dict[str, Any] | None:
    track, artist = song_identity(project)
    if not track or not artist:
        return None
    duration = float((project.get("audio") or {}).get("duration") or (project.get("source_metadata") or {}).get("duration") or 0)
    return _from_musixmatch(track, artist, duration) or _from_lrclib(track, artist, duration)


def suggested_lyrics_sources(project: dict[str, Any]) -> list[dict[str, str]]:
    track, artist = song_identity(project)
    query = f"{artist} {track} paroles".strip()
    encoded = urlencode({"q": query}).removeprefix("q=")
    return [
        {"name": "Genius", "url": f"https://genius.com/search?q={encoded}"},
        {"name": "Shazam", "url": f"https://www.google.com/search?q=site%3Ashazam.com+{encoded}"},
        {"name": "Paroles.net", "url": f"https://www.google.com/search?q=site%3Aparoles.net+{encoded}"},
    ]


def parse_lrc(text: str, total_duration: float = 0) -> list[dict[str, Any]]:
    timed: list[tuple[float, str]] = []
    for raw_line in text.splitlines():
        timestamps = list(LRC_TIMESTAMP.finditer(raw_line))
        lyric = LRC_TIMESTAMP.sub("", raw_line).strip()
        if not lyric:
            continue
        for timestamp in timestamps:
            start = int(timestamp.group(1)) * 60 + float(timestamp.group(2))
            timed.append((start, lyric))
    timed.sort(key=lambda item: item[0])
    lines: list[dict[str, Any]] = []
    for index, (start, lyric) in enumerate(timed):
        has_following = index + 1 < len(timed)
        following = timed[index + 1][0] if has_following else (total_duration or start + 4)
        boundary = following - 0.05 if has_following else following
        end = max(start + 0.5, min(boundary, start + 8))
        lines.append({"text": lyric, "start": round(start, 3), "end": round(end, 3), "words": []})
    return lines


def _plain_lines(text: str) -> list[str]:
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not SECTION_LINE.match(line) and not line.lstrip().startswith("*******")
    ]


def align_plain_lyrics(text: str, transcription: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], float]:
    online_lines = _plain_lines(text)
    if not online_lines or not transcription:
        return [], 0.0

    heard_words: list[dict[str, Any]] = []
    for line in transcription:
        words = line.get("words") or []
        if words:
            heard_words.extend(words)
            continue
        parts = _tokens(str(line.get("text") or ""))
        start, end = float(line.get("start") or 0), float(line.get("end") or 0)
        slot = max(0.05, (end - start) / max(1, len(parts)))
        heard_words.extend({"text": word, "start": start + index * slot, "end": start + (index + 1) * slot} for index, word in enumerate(parts))
    heard_words = [word for word in heard_words if _normalize(str(word.get("text") or ""))]
    if not heard_words:
        return [], 0.0

    online_words: list[dict[str, Any]] = []
    for line_index, line in enumerate(online_lines):
        online_words.extend({"text": word, "line": line_index} for word in _tokens(line))
    if not online_words:
        return [], 0.0

    expected = [_normalize(word["text"]) for word in online_words]
    heard = [_normalize(str(word["text"])) for word in heard_words]
    matcher = SequenceMatcher(None, expected, heard, autojunk=False)
    timings: list[dict[str, float] | None] = [None] * len(online_words)
    exact_matches = 0
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            remote_index, heard_index = block.a + offset, block.b + offset
            source_word = heard_words[heard_index]
            timings[remote_index] = {
                "start": float(source_word.get("start") or 0),
                "end": float(source_word.get("end") or source_word.get("start") or 0),
            }
            exact_matches += 1

    voice_start = float(heard_words[0].get("start") or 0)
    voice_end = float(heard_words[-1].get("end") or voice_start + 1)
    known = [index for index, timing in enumerate(timings) if timing]
    for index, timing in enumerate(timings):
        if timing:
            continue
        previous = max((item for item in known if item < index), default=None)
        following = min((item for item in known if item > index), default=None)
        left_index, left_time = (previous, timings[previous]["end"]) if previous is not None else (-1, voice_start)
        right_index, right_time = (following, timings[following]["start"]) if following is not None else (len(timings), voice_end)
        fraction = (index - left_index) / max(1, right_index - left_index)
        center = left_time + max(0, right_time - left_time) * fraction
        word_duration = max(0.08, min(0.45, max(0.1, right_time - left_time) / max(1, right_index - left_index) * 0.8))
        timings[index] = {"start": center, "end": center + word_duration}

    matched_lines: list[dict[str, Any]] = []
    for line_index, line in enumerate(online_lines):
        indexes = [index for index, word in enumerate(online_words) if word["line"] == line_index]
        words = [
            {
                "text": online_words[index]["text"],
                "start": round(float(timings[index]["start"]), 3),
                "end": round(float(timings[index]["end"]), 3),
                "score": 1.0 if expected[index] in heard else 0.5,
            }
            for index in indexes
        ]
        if words:
            matched_lines.append({
                "text": line,
                "start": words[0]["start"],
                "end": max(words[-1]["end"], words[0]["start"] + 0.3),
                "words": words,
            })
    character_similarity = SequenceMatcher(None, " ".join(expected), " ".join(heard), autojunk=False).ratio()
    confidence = max(exact_matches / max(1, len(expected)), character_similarity)
    return matched_lines, round(confidence, 3)


def improve_lyrics(project: dict[str, Any], supplied_text: str | None = None) -> dict[str, Any]:
    source = None if supplied_text is not None else find_online_lyrics(project)
    if supplied_text is not None:
        source = {
            "provider": "Texte fourni",
            "track": project.get("title"),
            "artist": "",
            "kind": "plain",
            "text": supplied_text,
            "catalog_score": 1.0,
            "attribution": "Texte fourni par l’utilisateur",
        }
    if not source:
        project["lyrics_match"] = {
            "status": "not_found",
            "message": "Aucun résultat dans les catalogues configurés.",
            "suggested_sources": suggested_lyrics_sources(project),
            "musixmatch_configured": bool(musixmatch_api_key()),
        }
        return project

    duration = float((project.get("audio") or {}).get("duration") or 0)
    if source["kind"] == "synced":
        matched = parse_lrc(str(source["text"]), duration)
        confidence = float(source.get("catalog_score") or 0)
    else:
        matched, confidence = align_plain_lyrics(str(source["text"]), project.get("lyrics") or [])
    if not matched or confidence < 0.18:
        project["lyrics_match"] = {
            "status": "low_confidence",
            "provider": source["provider"],
            "confidence": confidence,
            "message": "Les paroles trouvées ne correspondent pas assez à l’enregistrement.",
        }
        return project

    project.setdefault("lyrics_transcribed", project.get("lyrics") or [])
    project["lyrics"] = matched
    project["lyrics_match"] = {
        "status": "matched",
        "provider": source["provider"],
        "confidence": confidence,
        "track": source.get("track"),
        "artist": source.get("artist"),
        "attribution": source.get("attribution"),
        "message": f"Paroles rapprochées avec {source['provider']}.",
    }
    return project
