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


def test_ai_settings_api_exposes_only_the_openai_quality_pipeline(monkeypatch, tmp_path):
    _redirect_settings(monkeypatch, tmp_path)
    client = TestClient(app)

    response = client.put("/api/ai/settings", json={
        "enabled": True,
        "automatic": True,
        "monthly_budget_usd": 3,
    })

    assert response.status_code == 200
    assert response.json()["enabled"] is True
    assert response.json()["provider"] == "openai"
    assert response.json()["speech_model"] == "gpt-transcribe"
    assert response.json()["timestamp_model"] == "whisper-1"
    assert response.json()["keys"] == {"openai": False}


def test_app_shell_is_never_served_from_an_old_project_cache():
    client = TestClient(app)

    response = client.get("/?project=previously-opened-project")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert 'id="aiSettingsButton"' in response.text


def test_starting_review_for_unknown_project_returns_404(monkeypatch, tmp_path):
    _redirect_settings(monkeypatch, tmp_path)
    client = TestClient(app)

    response = client.post("/api/projects/unknown/ai-review")

    assert response.status_code == 404
