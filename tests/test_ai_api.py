from fastapi.testclient import TestClient

from app import ai_settings
from app.main import app


def _redirect_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(ai_settings, "SETTINGS_DIR", tmp_path)
    monkeypatch.setattr(ai_settings, "SETTINGS_FILE", tmp_path / "ai.json")
    monkeypatch.setattr(ai_settings, "SECRETS_FILE", tmp_path / "ai-secrets.json")
    monkeypatch.setattr(ai_settings, "USAGE_FILE", tmp_path / "ai-usage.json")
    for variable in ai_settings._SECRET_ENV.values():
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(ai_settings, "_protect_secret", lambda value: f"encrypted:{value}")
    monkeypatch.setattr(
        ai_settings,
        "_unprotect_secret",
        lambda value: value.removeprefix("encrypted:"),
    )


def test_ai_settings_api_defaults_to_the_local_quality_pipeline(monkeypatch, tmp_path):
    _redirect_settings(monkeypatch, tmp_path)
    client = TestClient(app)

    response = client.put("/api/ai/settings", json={
        "enabled": True,
        "automatic": True,
        "monthly_budget_usd": 3,
    })

    assert response.status_code == 200
    assert response.json()["enabled"] is True
    assert response.json()["local_qwen_enabled"] is True
    assert response.json()["provider"] == "qwen_local"
    assert response.json()["speech_model"] == "qwen3-forced-aligner-0.6b"
    assert response.json()["timestamp_model"] == "qwen3-forced-aligner-0.6b"
    assert response.json()["keys"] == {"groq": False, "openai": False}
    assert response.json()["capabilities"]["qwen_local"]["timed_support"] is True


def test_ai_settings_api_prefers_groq_when_its_key_is_saved(monkeypatch, tmp_path):
    _redirect_settings(monkeypatch, tmp_path)
    client = TestClient(app)

    response = client.put("/api/ai/settings", json={
        "enabled": True,
        "local_qwen_enabled": True,
        "groq_api_key": "gsk-test-secret",
    })

    assert response.status_code == 200
    assert response.json()["provider"] == "groq"
    assert response.json()["speech_model"] == "whisper-large-v3"
    assert response.json()["keys"] == {"groq": True, "openai": False}
    assert "gsk-test-secret" not in response.text


def test_app_shell_is_never_served_from_an_old_project_cache():
    client = TestClient(app)

    response = client.get("/?project=previously-opened-project")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert 'id="aiSettingsButton"' in response.text
    assert 'id="nextStepCard"' in response.text
    assert 'id="showLyricsToolsButton"' in response.text
    assert 'id="showTimingToolsButton"' in response.text
    assert 'id="correctionToolsPanel" class="correction-tools-panel hidden"' in response.text
    assert 'id="qualityConfigurationSummary"' in response.text


def test_starting_review_for_unknown_project_returns_404(monkeypatch, tmp_path):
    _redirect_settings(monkeypatch, tmp_path)
    client = TestClient(app)

    response = client.post("/api/projects/unknown/ai-review")

    assert response.status_code == 404
