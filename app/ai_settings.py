from __future__ import annotations

import base64
import ctypes
import json
import os
import tempfile
import threading
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from .store import PROJECTS_DIR


SETTINGS_DIR = Path(os.getenv("KARAOKE_SETTINGS_DIR", PROJECTS_DIR.parent / "settings"))
SETTINGS_FILE = SETTINGS_DIR / "ai.json"
SECRETS_FILE = SETTINGS_DIR / "ai-secrets.json"
USAGE_FILE = SETTINGS_DIR / "ai-usage.json"

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": False,
    "automatic": True,
    "local_qwen_enabled": True,
    "external_review_enabled": True,
    "monthly_budget_usd": 5.0,
}

OPENAI_TRANSCRIPTION_MODEL = "gpt-transcribe"

_LOCK = threading.RLock()
_SECRET_ENV = {
    "groq": "GROQ_API_KEY",
    "openai": "OPENAI_API_KEY",
}
_LEGACY_SETTING_KEYS = {
    "speech_provider",
    "speech_model",
    "analysis_provider",
    "analysis_model",
    "compatible_base_url",
    "compatible_model",
}
_LEGACY_SECRET_KEYS = {"anthropic", "compatible"}


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f"{path.stem}-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _remove_legacy_providers() -> None:
    """Remove providers that cannot deliver the required acoustic timing evidence."""
    with _LOCK:
        stored = _read_json(SETTINGS_FILE)
        if _LEGACY_SETTING_KEYS.intersection(stored):
            cleaned = {key: value for key, value in stored.items() if key in DEFAULT_SETTINGS}
            _atomic_write(SETTINGS_FILE, cleaned)
        secrets = _read_json(SECRETS_FILE)
        if _LEGACY_SECRET_KEYS.intersection(secrets):
            for key in _LEGACY_SECRET_KEYS:
                secrets.pop(key, None)
            _atomic_write(SECRETS_FILE, secrets)


def _protect_secret(value: str) -> str:
    if os.name != "nt":
        raise RuntimeError("Le stockage sécurisé des clés est disponible uniquement sous Windows.")
    source = value.encode("utf-8")
    source_buffer = ctypes.create_string_buffer(source)
    source_blob = _DataBlob(len(source), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    protected_blob = _DataBlob()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    if not crypt32.CryptProtectData(
        ctypes.byref(source_blob),
        ctypes.c_wchar_p("Karaoke Studio"),
        None,
        None,
        None,
        0x1,
        ctypes.byref(protected_blob),
    ):
        raise ctypes.WinError()
    try:
        protected = ctypes.string_at(protected_blob.pbData, protected_blob.cbData)
        return base64.b64encode(protected).decode("ascii")
    finally:
        kernel32.LocalFree(protected_blob.pbData)


def _unprotect_secret(value: str) -> str:
    if os.name != "nt":
        return ""
    try:
        protected = base64.b64decode(value)
    except (ValueError, TypeError):
        return ""
    protected_buffer = ctypes.create_string_buffer(protected)
    protected_blob = _DataBlob(
        len(protected), ctypes.cast(protected_buffer, ctypes.POINTER(ctypes.c_ubyte))
    )
    clear_blob = _DataBlob()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    if not crypt32.CryptUnprotectData(
        ctypes.byref(protected_blob), None, None, None, None, 0x1, ctypes.byref(clear_blob)
    ):
        return ""
    try:
        return ctypes.string_at(clear_blob.pbData, clear_blob.cbData).decode("utf-8")
    finally:
        kernel32.LocalFree(clear_blob.pbData)


def load_settings() -> dict[str, Any]:
    _remove_legacy_providers()
    with _LOCK:
        stored = _read_json(SETTINGS_FILE)
    settings = dict(DEFAULT_SETTINGS)
    settings.update({key: value for key, value in stored.items() if key in DEFAULT_SETTINGS})
    return validate_settings(settings)


def validate_settings(value: dict[str, Any]) -> dict[str, Any]:
    settings = dict(DEFAULT_SETTINGS)
    settings.update({key: item for key, item in value.items() if key in DEFAULT_SETTINGS})
    settings["enabled"] = bool(settings["enabled"])
    settings["automatic"] = bool(settings["automatic"])
    settings["local_qwen_enabled"] = bool(settings["local_qwen_enabled"])
    settings["external_review_enabled"] = bool(settings["external_review_enabled"])

    try:
        budget = float(settings["monthly_budget_usd"])
    except (TypeError, ValueError):
        budget = 5.0
    settings["monthly_budget_usd"] = round(min(1000.0, max(0.1, budget)), 2)
    return settings


def save_settings(value: dict[str, Any]) -> dict[str, Any]:
    settings = validate_settings(value)
    with _LOCK:
        _atomic_write(SETTINGS_FILE, settings)
    return settings


def get_secret(provider: str) -> str:
    environment = os.getenv(_SECRET_ENV.get(provider, ""), "").strip()
    if environment:
        return environment
    with _LOCK:
        protected = str(_read_json(SECRETS_FILE).get(provider) or "")
    return _unprotect_secret(protected) if protected else ""


def set_secret(provider: str, value: str) -> None:
    if provider not in _SECRET_ENV:
        raise ValueError("Fournisseur de clé inconnu.")
    with _LOCK:
        secrets = _read_json(SECRETS_FILE)
        if value.strip():
            secrets[provider] = _protect_secret(value.strip())
        else:
            secrets.pop(provider, None)
        _atomic_write(SECRETS_FILE, secrets)


def _usage_month() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def _empty_usage() -> dict[str, Any]:
    return {
        "month": _usage_month(),
        "estimated_cost_usd": 0.0,
        "audio_seconds": 0.0,
        "requests": 0,
        "providers": {
            "groq": {"requests": 0, "audio_seconds": 0.0, "estimated_cost_usd": 0.0},
            "openai": {"requests": 0, "audio_seconds": 0.0, "estimated_cost_usd": 0.0},
        },
    }


def current_usage() -> dict[str, Any]:
    with _LOCK:
        usage = _read_json(USAGE_FILE)
    if usage.get("month") != _usage_month():
        return _empty_usage()
    result = {
        "month": usage["month"],
        "estimated_cost_usd": round(float(usage.get("estimated_cost_usd") or 0), 4),
        "audio_seconds": round(float(usage.get("audio_seconds") or 0), 1),
        "requests": int(usage.get("requests") or 0),
        "providers": {},
    }
    stored_providers = usage.get("providers") or {}
    for provider in ("groq", "openai"):
        stored = stored_providers.get(provider) or {}
        result["providers"][provider] = {
            "requests": int(stored.get("requests") or 0),
            "audio_seconds": round(float(stored.get("audio_seconds") or 0), 1),
            "estimated_cost_usd": round(float(stored.get("estimated_cost_usd") or 0), 4),
        }
    return result


def ensure_budget(projected_cost_usd: float) -> None:
    settings = load_settings()
    usage = current_usage()
    if usage["estimated_cost_usd"] + projected_cost_usd > settings["monthly_budget_usd"] + 1e-9:
        raise RuntimeError(
            "Le plafond mensuel du contrôle IA est atteint. Augmentez-le dans les réglages pour continuer."
        )


def record_usage(
    *,
    cost_usd: float,
    audio_seconds: float,
    requests: int = 1,
    provider: str = "",
) -> None:
    with _LOCK:
        usage = current_usage()
        safe_cost = max(0.0, cost_usd)
        safe_seconds = max(0.0, audio_seconds)
        safe_requests = max(0, int(requests))
        usage["estimated_cost_usd"] = round(usage["estimated_cost_usd"] + safe_cost, 6)
        usage["audio_seconds"] = round(usage["audio_seconds"] + safe_seconds, 3)
        usage["requests"] += safe_requests
        if provider in usage["providers"]:
            provider_usage = usage["providers"][provider]
            provider_usage["estimated_cost_usd"] = round(
                provider_usage["estimated_cost_usd"] + safe_cost, 6
            )
            provider_usage["audio_seconds"] = round(
                provider_usage["audio_seconds"] + safe_seconds, 3
            )
            provider_usage["requests"] += safe_requests
        _atomic_write(USAGE_FILE, usage)


def public_settings() -> dict[str, Any]:
    from .qwen_alignment import public_status as qwen_public_status

    settings = load_settings()
    usage = current_usage()
    keys = {
        "groq": bool(get_secret("groq")),
        "openai": bool(get_secret("openai")),
    }
    external_provider = (
        "groq" if keys["groq"] else "openai" if keys["openai"] else ""
    ) if settings["external_review_enabled"] else ""
    if external_provider == "groq":
        speech_model = timestamp_model = "whisper-large-v3"
    elif external_provider == "openai":
        speech_model, timestamp_model = OPENAI_TRANSCRIPTION_MODEL, "whisper-1"
    else:
        speech_model = timestamp_model = "qwen3-forced-aligner-0.6b"
    return {
        **settings,
        "provider": external_provider or "qwen_local",
        "speech_model": speech_model,
        "timestamp_model": timestamp_model,
        "keys": keys,
        "qwen": qwen_public_status(),
        "usage": usage,
        "capabilities": {
            "qwen_local": {
                "audio": True,
                "timed_support": True,
                "description": (
                    "Qwen ForcedAligner recale localement les paroles exactes, sans envoyer l’audio."
                ),
            },
            "groq": {
                "audio": True,
                "timed_support": True,
                "description": (
                    "Whisper Large V3 fournit gratuitement une seconde écoute et des timestamps."
                ),
            },
            "openai": {
                "audio": True,
                "timed_support": True,
                "description": (
                    "GPT Transcribe écoute la voix isolée, Whisper fournit les timestamps, "
                    "puis l’alignement local valide toute correction."
                ),
            },
        },
    }
