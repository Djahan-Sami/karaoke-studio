import os

import pytest

from app import ai_settings


def _redirect_files(monkeypatch, tmp_path):
    monkeypatch.setattr(ai_settings, "SETTINGS_DIR", tmp_path)
    monkeypatch.setattr(ai_settings, "SETTINGS_FILE", tmp_path / "ai.json")
    monkeypatch.setattr(ai_settings, "SECRETS_FILE", tmp_path / "ai-secrets.json")
    monkeypatch.setattr(ai_settings, "USAGE_FILE", tmp_path / "ai-usage.json")
    for variable in ai_settings._SECRET_ENV.values():
        monkeypatch.delenv(variable, raising=False)


def test_compatible_provider_requires_a_secure_or_local_url():
    with pytest.raises(ValueError):
        ai_settings.validate_settings({
            "speech_provider": "compatible",
            "compatible_base_url": "http://example.com/v1",
            "compatible_model": "speech-model",
        })

    result = ai_settings.validate_settings({
        "speech_provider": "compatible",
        "compatible_base_url": "http://127.0.0.1:9000/v1",
        "compatible_model": "speech-model",
    })
    assert result["compatible_base_url"] == "http://127.0.0.1:9000/v1"


@pytest.mark.skipif(os.name != "nt", reason="Le coffre DPAPI est spécifique à Windows")
def test_api_key_is_encrypted_and_never_exposed(monkeypatch, tmp_path):
    _redirect_files(monkeypatch, tmp_path)

    ai_settings.set_secret("openai", "sk-test-secret")

    raw = ai_settings.SECRETS_FILE.read_text(encoding="utf-8")
    assert "sk-test-secret" not in raw
    assert ai_settings.get_secret("openai") == "sk-test-secret"
    public = ai_settings.public_settings()
    assert public["keys"]["openai"] is True
    assert "sk-test-secret" not in str(public)


def test_monthly_budget_blocks_the_next_request(monkeypatch, tmp_path):
    _redirect_files(monkeypatch, tmp_path)
    ai_settings.save_settings({"monthly_budget_usd": 1.0})
    ai_settings.record_usage(cost_usd=0.9, audio_seconds=60)

    with pytest.raises(RuntimeError, match="plafond mensuel"):
        ai_settings.ensure_budget(0.11)

    ai_settings.ensure_budget(0.1)
