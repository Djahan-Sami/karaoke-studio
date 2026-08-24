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


def test_legacy_inferior_providers_and_keys_are_removed(monkeypatch, tmp_path):
    _redirect_files(monkeypatch, tmp_path)
    ai_settings._atomic_write(ai_settings.SETTINGS_FILE, {
        "enabled": True,
        "automatic": True,
        "analysis_provider": "anthropic",
        "analysis_model": "claude-haiku-4-5",
        "speech_provider": "compatible",
        "compatible_base_url": "https://example.com/v1",
    })
    ai_settings._atomic_write(ai_settings.SECRETS_FILE, {
        "anthropic": "old-encrypted-value",
        "compatible": "old-encrypted-value",
    })

    settings = ai_settings.load_settings()

    assert settings == {
        "enabled": True,
        "automatic": True,
        "local_qwen_enabled": True,
        "external_review_enabled": True,
        "monthly_budget_usd": 5.0,
    }
    raw_settings = ai_settings.SETTINGS_FILE.read_text(encoding="utf-8")
    raw_secrets = ai_settings.SECRETS_FILE.read_text(encoding="utf-8")
    assert "anthropic" not in raw_settings
    assert "compatible" not in raw_settings
    assert "anthropic" not in raw_secrets
    assert "compatible" not in raw_secrets


@pytest.mark.parametrize("provider,secret", [
    ("openai", "sk-test-secret"),
    ("groq", "gsk-test-secret"),
])
@pytest.mark.skipif(os.name != "nt", reason="Le coffre DPAPI est spécifique à Windows")
def test_api_key_is_encrypted_and_never_exposed(monkeypatch, tmp_path, provider, secret):
    _redirect_files(monkeypatch, tmp_path)

    ai_settings.set_secret(provider, secret)

    raw = ai_settings.SECRETS_FILE.read_text(encoding="utf-8")
    assert secret not in raw
    assert ai_settings.get_secret(provider) == secret
    public = ai_settings.public_settings()
    assert public["keys"][provider] is True
    assert secret not in str(public)


def test_monthly_budget_blocks_the_next_request(monkeypatch, tmp_path):
    _redirect_files(monkeypatch, tmp_path)
    ai_settings.save_settings({"monthly_budget_usd": 1.0})
    ai_settings.record_usage(cost_usd=0.9, audio_seconds=60)

    with pytest.raises(RuntimeError, match="plafond mensuel"):
        ai_settings.ensure_budget(0.11)

    ai_settings.ensure_budget(0.1)


def test_usage_identifies_which_online_provider_was_really_used(monkeypatch, tmp_path):
    _redirect_files(monkeypatch, tmp_path)

    ai_settings.record_usage(
        cost_usd=0.0,
        audio_seconds=185,
        requests=1,
        provider="groq",
    )

    usage = ai_settings.current_usage()
    assert usage["requests"] == 1
    assert usage["providers"]["groq"] == {
        "requests": 1,
        "audio_seconds": 185.0,
        "estimated_cost_usd": 0.0,
    }
    assert usage["providers"]["openai"]["requests"] == 0
