import json

from app import ai_review
from app.ai_review import (
    _quality_is_strictly_better,
    _transcription_context,
    audit_transcript,
    timed_transcription_to_lines,
)


def test_transcription_context_uses_spelling_hints_not_full_lyrics():
    context = _transcription_context({
        "title": "Le jour le plus froid du monde",
        "artist": "Dionysos",
        "lyrics": [
            {"text": "On dit que je suis né avec le cœur gelé"},
            {"text": "Madeleine réparait les mécaniques extraordinaires"},
        ],
    })

    assert "Dionysos" in context
    assert "Madeleine" in context
    assert "extraordinaires" in context
    assert "On dit que je suis né" not in context
    assert len(context) <= 850


def test_gpt_transcribe_receives_language_and_spelling_context(monkeypatch, tmp_path):
    audio = tmp_path / "voice.mp3"
    audio.write_bytes(b"test-audio")
    captured = {}

    def fake_http(url, **kwargs):
        captured["url"] = url
        captured["body"] = kwargs["body"].decode("utf-8", errors="replace")
        return {"text": "bonjour"}

    monkeypatch.setattr(ai_review, "_http_json", fake_http)

    result = ai_review._transcribe(
        audio,
        api_key="sk-test",
        model="gpt-transcribe",
        language="fr",
        context="Titre et vocabulaire",
    )

    assert result == {"text": "bonjour"}
    assert captured["url"].endswith("/audio/transcriptions")
    assert 'name="languages[]"' in captured["body"]
    assert 'name="prompt"' in captured["body"]
    assert "Titre et vocabulaire" in captured["body"]


def test_groq_transcription_uses_compatible_endpoint_and_word_timestamps(monkeypatch, tmp_path):
    audio = tmp_path / "voice.mp3"
    audio.write_bytes(b"test-audio")
    captured = {}

    def fake_http(url, **kwargs):
        captured["url"] = url
        captured["body"] = kwargs["body"].decode("utf-8", errors="replace")
        captured["provider_name"] = kwargs["provider_name"]
        return {"text": "bonjour"}

    monkeypatch.setattr(ai_review, "_http_json", fake_http)
    result = ai_review._transcribe(
        audio,
        api_key="gsk-test",
        model="whisper-large-v3",
        language="fr",
        context="Titre et vocabulaire",
        timed=True,
        base_url=ai_review.GROQ_BASE_URL,
        provider_name="Groq",
    )

    assert result == {"text": "bonjour"}
    assert captured["url"].startswith(ai_review.GROQ_BASE_URL)
    assert captured["provider_name"] == "Groq"
    assert 'name="language"' in captured["body"]
    assert 'name="languages[]"' not in captured["body"]
    assert captured["body"].count('name="timestamp_granularities[]"') == 2


def test_http_requests_identify_the_local_app_instead_of_python_urllib(monkeypatch):
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps({"ok": True}).encode()

    def fake_urlopen(request, timeout):
        captured["user_agent"] = request.get_header("User-agent")
        captured["accept"] = request.get_header("Accept")
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(ai_review.urllib.request, "urlopen", fake_urlopen)

    assert ai_review._http_json("https://api.example.test/models") == {"ok": True}
    assert captured == {
        "user_agent": "KaraokeStudio/0.1",
        "accept": "application/json",
        "timeout": 240,
    }


def test_audit_transcript_matches_accents_and_flags_missing_lines():
    lines = [
        {"text": "J’adore ton look et tes yeux"},
        {"text": "Cette ligne n'est jamais chantée"},
    ]

    report = audit_transcript(lines, "J'adore ton look et tes yeux qui jettent des lasers")

    assert report["confirmed_lines"] == 1
    assert report["missing_lines"] == 1
    assert report["issues"][0]["line_number"] == 2


def test_short_line_requires_an_exact_match():
    report = audit_transcript([{"text": "Oh Gaëlle"}], "Oh belle, si tu savais")

    assert report["confirmed_lines"] == 0
    assert report["issues"][0]["status"] != "confirmed"


def test_timed_transcription_assigns_words_to_segments():
    response = {
        "segments": [
            {"text": "Bonjour le monde", "start": 1.0, "end": 2.6},
            {"text": "Encore une fois", "start": 3.0, "end": 4.3},
        ],
        "words": [
            {"word": "Bonjour", "start": 1.0, "end": 1.5},
            {"word": "le", "start": 1.6, "end": 1.8},
            {"word": "monde", "start": 1.9, "end": 2.5},
            {"word": "Encore", "start": 3.0, "end": 3.5},
            {"word": "une", "start": 3.6, "end": 3.8},
            {"word": "fois", "start": 3.9, "end": 4.2},
        ],
    }

    lines = timed_transcription_to_lines(response)

    assert len(lines) == 2
    assert [word["text"] for word in lines[0]["words"]] == ["Bonjour", "le", "monde"]
    assert lines[1]["start"] == 3.0


def test_timed_transcription_keeps_words_without_segments():
    lines = timed_transcription_to_lines({
        "words": [
            {"word": "Salut", "start": 0.4, "end": 0.8},
            {"word": "toi", "start": 0.9, "end": 1.2},
        ]
    })

    assert lines == [{
        "text": "Salut toi",
        "start": 0.4,
        "end": 1.2,
        "words": [
            {"text": "Salut", "start": 0.4, "end": 0.8, "score": 0.72},
            {"text": "toi", "start": 0.9, "end": 1.2, "score": 0.72},
        ],
    }]


def test_ai_timing_review_never_increases_total_uncertainty():
    existing = {"unreliable_count": 4, "review_count": 0}

    assert _quality_is_strictly_better(
        {"unreliable_count": 2, "review_count": 1}, existing
    )
    assert _quality_is_strictly_better(
        {"unreliable_count": 0, "review_count": 4}, existing
    )
    assert not _quality_is_strictly_better(
        {"unreliable_count": 0, "review_count": 5}, existing
    )
    assert not _quality_is_strictly_better(existing, existing)


def test_ai_timing_review_never_degrades_an_individual_reliable_line():
    existing = {
        "unreliable_count": 1,
        "review_count": 0,
        "lines": [{"status": "reliable"}, {"status": "unreliable"}],
    }
    candidate = {
        "unreliable_count": 0,
        "review_count": 1,
        "lines": [{"status": "review"}, {"status": "reliable"}],
    }

    assert not _quality_is_strictly_better(candidate, existing)


def test_external_key_is_not_used_when_online_listening_is_disabled(monkeypatch):
    monkeypatch.setattr(ai_review, "load_settings", lambda: {
        "enabled": True,
        "automatic": True,
        "local_qwen_enabled": False,
        "external_review_enabled": False,
    })
    monkeypatch.setattr(ai_review, "get_secret", lambda _provider: "stored-key")

    assert ai_review.automatic_review_available() is False
