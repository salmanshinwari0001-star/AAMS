"""AI model, provider, web search, and voice settings stored outside Git.

Settings and optional API keys are saved as plain JSON under ``DATA_DIR``
(outside the repository; no encryption as requested by the operator). Keys
supplied via environment variables always take precedence, and secrets are
never logged or returned unmasked for display.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app import database
from app.ai.ai_security import redact_secrets

CONFIG_FILENAME = "ai_config.json"
SECRETS_FILENAME = "ai_secrets.json"

ProviderType = Literal["none", "ollama", "openai_compatible", "huggingface"]
SearchProviderType = Literal["duckduckgo", "custom_json"]
LanguageType = Literal["ps", "fa", "en"]
SttEngineType = Literal["faster_whisper", "disabled"]
TtsEngineType = Literal["auto", "pyttsx3", "windows_sapi", "disabled"]
WhatsAppProviderType = Literal["draft_only", "meta_cloud"]


class AISettings(BaseModel):
    """Validated configuration for the Adeeb AI Assistant."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    provider: ProviderType = "ollama"
    model_id: str = Field(default="qwen2.5:7b-instruct", max_length=200)
    ollama_host: str = Field(default="http://127.0.0.1:11434", max_length=255)
    remote_api_base: str = Field(default="https://api.openai.com/v1", max_length=255)
    api_key_env_var: str = Field(default="AMS_AI_API_KEY", max_length=80)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(default=1024, ge=64, le=16384)
    max_steps: int = Field(default=6, ge=1, le=20)
    timeout_seconds: int = Field(default=60, ge=5, le=300)

    web_search_enabled: bool = True
    web_search_provider: SearchProviderType = "duckduckgo"
    web_search_endpoint: str = Field(default="", max_length=255)
    web_timeout_seconds: int = Field(default=15, ge=3, le=60)
    web_max_results: int = Field(default=5, ge=1, le=10)

    stt_engine: SttEngineType = "faster_whisper"
    stt_model_dir: str = Field(default="", max_length=500)
    stt_language: LanguageType = "ps"
    default_record_seconds: int = Field(default=15, ge=1, le=180)

    tts_engine: TtsEngineType = "auto"
    tts_voice: str = Field(default="", max_length=200)
    tts_rate: int = Field(default=165, ge=80, le=300)

    ui_language: LanguageType = "en"
    allow_write_proposals: bool = True

    # Explicit privacy approval required before ANY student data may be sent to
    # an external (non-loopback) AI provider. Local Ollama never needs this.
    external_provider_approved: bool = False

    # Retention policy for the local AI assistant database (Phase 5, Task 9).
    ai_conversation_retention_days: int = Field(default=90, ge=1, le=3650)
    ai_audit_retention_days: int = Field(default=365, ge=1, le=3650)

    # WhatsApp Business integration (Phase 5, Task 7). Draft-only by default:
    # no message is ever transmitted unless an official provider is configured.
    whatsapp_enabled: bool = False
    whatsapp_provider: WhatsAppProviderType = "draft_only"
    whatsapp_api_base: str = Field(default="https://graph.facebook.com", max_length=255)
    whatsapp_api_version: str = Field(default="v20.0", max_length=20)
    whatsapp_phone_number_id: str = Field(default="", max_length=64)
    whatsapp_access_token_env_var: str = Field(default="AMS_WHATSAPP_TOKEN", max_length=80)
    whatsapp_sender_label: str = Field(default="", max_length=120)
    whatsapp_default_language: LanguageType = "ps"

    @field_validator("whatsapp_api_base")
    @classmethod
    def check_whatsapp_endpoint(cls, value: str) -> str:
        if not value:
            return "https://graph.facebook.com"
        parsed = urlparse(value)
        is_loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        if parsed.scheme not in {"https", "http"} or not parsed.hostname:
            raise ValueError("WhatsApp API endpoint must be a valid http(s) URL.")
        if parsed.scheme == "http" and not is_loopback:
            raise ValueError("WhatsApp API endpoint must use https:// (http is allowed only on localhost).")
        if parsed.username or parsed.password:
            raise ValueError("Do not embed credentials inside the WhatsApp API endpoint URL.")
        return value.rstrip("/")

    @field_validator("ollama_host")
    @classmethod
    def check_ollama_loopback(cls, value: str) -> str:
        parsed = urlparse(value)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.username
            or parsed.password
        ):
            raise ValueError("For privacy, Ollama host must use a local http loopback address.")
        return value.rstrip("/")

    @field_validator("remote_api_base")
    @classmethod
    def check_remote_endpoint(cls, value: str) -> str:
        if not value:
            return ""
        parsed = urlparse(value)
        is_loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        if parsed.scheme not in {"https", "http"} or not parsed.hostname:
            raise ValueError("Remote API endpoint must be a valid http(s) URL.")
        if parsed.scheme == "http" and not is_loopback:
            raise ValueError("Remote API endpoints must use https:// (http is allowed only on localhost).")
        if parsed.username or parsed.password:
            raise ValueError("Do not embed credentials inside the API endpoint URL.")
        return value.rstrip("/")

    @field_validator("web_search_endpoint")
    @classmethod
    def check_search_endpoint(cls, value: str) -> str:
        if not value:
            return ""
        parsed = urlparse(value)
        is_loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        if parsed.scheme not in {"https", "http"} or not parsed.hostname:
            raise ValueError("Search endpoint must be a valid http(s) URL.")
        if parsed.scheme == "http" and not is_loopback:
            raise ValueError("Search endpoint must use https:// except on localhost.")
        return value.rstrip("/")


def get_config_path() -> Path:
    return Path(database.DATA_DIR) / CONFIG_FILENAME


def get_secrets_path() -> Path:
    return Path(database.DATA_DIR) / SECRETS_FILENAME


def load_ai_settings() -> AISettings:
    """Load settings from ``DATA_DIR/ai_config.json`` or return safe defaults."""
    path = get_config_path()
    if not path.is_file():
        return AISettings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return AISettings()
        return AISettings.model_validate(raw)
    except (OSError, ValueError, TypeError):
        return AISettings()


def save_ai_settings(settings: AISettings) -> Path:
    """Persist validated non-secret settings to ``DATA_DIR/ai_config.json``."""
    validated = AISettings.model_validate(settings.model_dump())
    path = get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(validated.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)
    return path


def reset_ai_settings() -> AISettings:
    """Reset AI settings to defaults (does not touch AAMS database or backups)."""
    defaults = AISettings()
    save_ai_settings(defaults)
    return defaults


def _read_secrets_file() -> dict[str, str]:
    path = get_secrets_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}
    except (OSError, ValueError, TypeError):
        pass
    return {}


def save_api_key(provider: str, api_key: str | None) -> None:
    """Store (or clear) a provider API key in plain JSON outside the Git repo."""
    key_name = (provider or "").strip().lower()
    if not key_name:
        raise ValueError("Provider name is required.")
    secrets = _read_secrets_file()
    cleaned = (api_key or "").strip()
    if cleaned:
        secrets[key_name] = cleaned
    else:
        secrets.pop(key_name, None)
    path = get_secrets_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(secrets, indent=2), encoding="utf-8")
    try:
        if os.name != "nt":
            os.chmod(temp, 0o600)
    except OSError:
        pass
    os.replace(temp, path)


def get_api_key(settings: AISettings | None = None, provider: str | None = None) -> str | None:
    """Resolve API key from environment variable first, then external secrets file."""
    cfg = settings or load_ai_settings()
    target = (provider or cfg.provider).strip().lower()
    candidates: list[str] = []
    if cfg.api_key_env_var:
        candidates.append(cfg.api_key_env_var)
    if target == "openai_compatible":
        candidates += ["OPENAI_API_KEY", "AMS_AI_API_KEY"]
    elif target == "huggingface":
        candidates += ["HF_TOKEN", "HUGGINGFACEHUB_API_TOKEN", "AMS_AI_API_KEY"]
    for env_name in candidates:
        value = os.environ.get(env_name, "").strip()
        if value:
            return value
    stored = _read_secrets_file().get(target, "").strip()
    return stored or None


def get_whatsapp_token(settings: AISettings | None = None) -> str | None:
    """Resolve the WhatsApp Business access token from environment or secrets file."""
    cfg = settings or load_ai_settings()
    candidates = [cfg.whatsapp_access_token_env_var, "AMS_WHATSAPP_TOKEN", "WHATSAPP_ACCESS_TOKEN"]
    for env_name in candidates:
        if not env_name:
            continue
        value = os.environ.get(env_name, "").strip()
        if value:
            return value
    stored = _read_secrets_file().get("whatsapp", "").strip()
    return stored or None


def save_whatsapp_token(access_token: str | None) -> None:
    """Store (or clear) the WhatsApp Business access token outside Git."""
    secrets = _read_secrets_file()
    cleaned = (access_token or "").strip()
    if cleaned:
        secrets["whatsapp"] = cleaned
    else:
        secrets.pop("whatsapp", None)
    path = get_secrets_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(secrets, indent=2), encoding="utf-8")
    try:
        if os.name != "nt":
            os.chmod(temp, 0o600)
    except OSError:
        pass
    os.replace(temp, path)


def mask_secret(value: str | None) -> str:
    """Return a non-sensitive display mask for UI fields."""
    if not value:
        return ""
    if len(value) <= 6:
        return "***"
    return f"{value[:2]}…{value[-3:]}"


def check_model_availability(settings: AISettings | None = None, *, timeout: float = 4.0) -> dict:
    """Check whether the configured provider/model is reachable without downloading anything."""
    cfg = settings or load_ai_settings()
    if cfg.provider == "none":
        return {"available": False, "provider": "none", "models": [], "message": "No AI model provider selected."}
    if cfg.provider == "ollama":
        url = f"{cfg.ollama_host}/api/tags"
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=min(timeout, cfg.timeout_seconds)) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                data = {}
            raw_models = data.get("models", [])
            if not isinstance(raw_models, list):
                raw_models = []
            models = [m.get("name", "") for m in raw_models if isinstance(m, dict) and m.get("name")]
            has_model = any(cfg.model_id == m or m.startswith(cfg.model_id + ":") for m in models)
            return {
                "available": has_model,
                "provider": "ollama",
                "models": models,
                "message": (
                    f"Ollama ready ({cfg.model_id})"
                    if has_model
                    else f"Ollama reachable, but model '{cfg.model_id}' is not installed locally."
                ),
            }
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            return {
                "available": False,
                "provider": "ollama",
                "models": [],
                "message": f"Local Ollama server is unavailable: {redact_secrets(str(exc))}",
            }
    api_key = get_api_key(cfg)
    if not api_key:
        return {
            "available": False,
            "provider": cfg.provider,
            "models": [],
            "message": f"API key missing for provider '{cfg.provider}'. Configure it in AI Settings or environment variables.",
        }
    if not cfg.external_provider_approved:
        return {
            "available": False,
            "provider": cfg.provider,
            "models": [],
            "message": (
                "External AI provider requires explicit privacy approval in AI Settings "
                "before any data is sent. Local Ollama works fully offline."
            ),
        }
    if cfg.provider == "openai_compatible":
        if not cfg.remote_api_base:
            return {"available": False, "provider": cfg.provider, "models": [], "message": "Remote API endpoint is empty."}
        url = f"{cfg.remote_api_base}/models"
        try:
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}"}, method="GET")
            with urllib.request.urlopen(req, timeout=min(timeout, cfg.timeout_seconds)) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                return {
                    "available": False,
                    "provider": cfg.provider,
                    "models": [],
                    "message": "Remote endpoint returned an unexpected response (expected a JSON object).",
                }
            raw_models = data.get("data", [])
            if not isinstance(raw_models, list):
                raw_models = []
            models = [m.get("id", "") for m in raw_models if isinstance(m, dict) and m.get("id")]
            return {
                "available": True,
                "provider": cfg.provider,
                "models": models[:50],
                "message": f"Connected to {cfg.remote_api_base} ({len(models)} models listed).",
            }
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            return {
                "available": False,
                "provider": cfg.provider,
                "models": [],
                "message": f"Remote endpoint check failed: {redact_secrets(str(exc), (api_key,))}",
            }
    return {
        "available": bool(cfg.model_id and api_key),
        "provider": "huggingface",
        "models": [cfg.model_id] if cfg.model_id else [],
        "message": f"Hugging Face provider configured for '{cfg.model_id}'.",
    }
