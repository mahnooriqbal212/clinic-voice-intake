"""Tests for loading and checking the app settings."""

import pytest
from pydantic import ValidationError

from app.config import MIN_JWT_SECRET_LENGTH, PLACEHOLDER, AppEnv, Settings, get_settings
from tests.conftest import FAKE_ENV

STRONG_JWT_SECRET = "s" * MIN_JWT_SECRET_LENGTH


def set_env(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    """Set environment variables for one test only (jwt_secret -> JWT_SECRET)."""
    for name, value in values.items():
        monkeypatch.setenv(name.upper(), value)


def test_loads_valid_settings():
    settings = Settings()
    assert settings.app_env == AppEnv.DEVELOPMENT
    assert settings.jwt_expire_minutes == 15


def test_secrets_are_hidden_when_printed():
    settings = Settings()
    assert str(settings.jwt_secret) == "**********"
    assert FAKE_ENV["JWT_SECRET"] not in repr(settings)


def test_missing_required_setting_stops_the_app(monkeypatch):
    monkeypatch.delenv("JWT_SECRET")
    with pytest.raises(ValidationError, match="jwt_secret"):
        Settings()


def test_empty_setting_counts_as_missing(monkeypatch):
    set_env(monkeypatch, jwt_secret="")
    with pytest.raises(ValidationError, match="jwt_secret"):
        Settings()


def test_invalid_setting_error_never_shows_values(monkeypatch):
    set_env(monkeypatch, jwt_expire_minutes="not-a-number")
    with pytest.raises(ValidationError) as error:
        Settings()
    assert "not-a-number" not in str(error.value)
    assert FAKE_ENV["JWT_SECRET"] not in str(error.value)


def test_development_allows_placeholder_secrets(monkeypatch):
    set_env(monkeypatch, jwt_secret=PLACEHOLDER)
    assert Settings().app_env == AppEnv.DEVELOPMENT


@pytest.mark.parametrize("secret_name", ["database_url", "redis_url"])
def test_production_rejects_placeholder_secrets(monkeypatch, secret_name):
    set_env(monkeypatch, app_env="production", jwt_secret=STRONG_JWT_SECRET)
    set_env(monkeypatch, **{secret_name: f"something-{PLACEHOLDER}-inside"})
    with pytest.raises(ValidationError, match=f"{secret_name} still contains"):
        Settings()


@pytest.mark.parametrize("bad_key", [PLACEHOLDER, "too-short", "x" * 44])
def test_invalid_encryption_key_is_rejected(monkeypatch, bad_key):
    set_env(monkeypatch, encryption_key=bad_key)
    with pytest.raises(ValidationError, match="encryption_key must be a valid Fernet key") as error:
        Settings()
    assert bad_key not in str(error.value)


def test_production_rejects_short_jwt_secret(monkeypatch):
    set_env(monkeypatch, app_env="production", jwt_secret="too-short")
    with pytest.raises(ValidationError, match="jwt_secret must be at least"):
        Settings()


def test_production_accepts_strong_secrets(monkeypatch):
    set_env(monkeypatch, app_env="production", jwt_secret=STRONG_JWT_SECRET)
    assert Settings().app_env == AppEnv.PRODUCTION


def test_unknown_app_env_is_rejected(monkeypatch):
    set_env(monkeypatch, app_env="prodction")
    with pytest.raises(ValidationError, match="app_env"):
        Settings()


def test_trailing_slash_is_removed_from_frontend_origin(monkeypatch):
    set_env(monkeypatch, frontend_origin="http://frontend.test/")
    assert Settings().frontend_origin == "http://frontend.test"


def test_session_defaults(monkeypatch):
    monkeypatch.delenv("JWT_EXPIRE_MINUTES")
    settings = Settings()
    assert settings.jwt_expire_minutes == 30
    assert settings.session_max_hours == 10


def test_token_longer_than_session_is_rejected(monkeypatch):
    set_env(monkeypatch, jwt_expire_minutes="61", session_max_hours="1")
    with pytest.raises(ValidationError, match="session_max_hours"):
        Settings()


def test_token_as_long_as_session_is_allowed(monkeypatch):
    set_env(monkeypatch, jwt_expire_minutes="60", session_max_hours="1")
    assert Settings().session_max_hours == 1


def test_settings_are_read_once_and_reused():
    assert get_settings() is get_settings()


def test_patient_link_limit_defaults():
    settings = Settings()
    assert settings.patient_max_requests == 300
    assert settings.patient_ip_max_bad_links == 30
    assert settings.patient_window_minutes == 15


@pytest.mark.parametrize("name", ["patient_max_requests", "patient_ip_max_bad_links", "patient_window_minutes"])
def test_patient_link_limits_must_be_positive(monkeypatch, name):
    set_env(monkeypatch, **{name: "0"})
    with pytest.raises(ValidationError, match=name):
        Settings()


def test_guideline_search_defaults():
    settings = Settings()
    assert settings.pinecone_api_key is None
    assert settings.pinecone_namespace == "guidelines-development"
    assert settings.pinecone_timeout_seconds == 5
    assert settings.retrieval_top_k == 3
    assert settings.retrieval_cache_hours == 24
    assert 0 <= settings.retrieval_min_score <= 1


@pytest.mark.parametrize("score", ["-0.1", "1.5"])
def test_min_score_must_be_between_zero_and_one(monkeypatch, score):
    set_env(monkeypatch, retrieval_min_score=score)
    with pytest.raises(ValidationError, match="retrieval_min_score"):
        Settings()


@pytest.mark.parametrize("name", ["retrieval_top_k", "retrieval_cache_hours", "pinecone_timeout_seconds"])
def test_guideline_search_numbers_must_be_positive(monkeypatch, name):
    set_env(monkeypatch, **{name: "0"})
    with pytest.raises(ValidationError, match=name):
        Settings()


def test_language_model_defaults():
    settings = Settings()
    assert settings.llm_emergency_model == "groq:openai/gpt-oss-20b"
    assert settings.llm_extraction_model == "groq:openai/gpt-oss-20b"
    assert settings.llm_question_model == "groq:openai/gpt-oss-120b"
    assert settings.llm_summary_model == "openai:gpt-5.4-mini"
    assert (settings.llm_timeout_seconds, settings.llm_summary_timeout_seconds) == (8, 25)


def test_voice_defaults():
    settings = Settings()
    assert settings.stt_model == "openai:gpt-4o-transcribe"
    assert settings.llm_transliteration_model == "groq:openai/gpt-oss-20b"
    assert settings.stt_timeout_seconds == 20
    assert (settings.voice_max_seconds, settings.voice_max_kilobytes, settings.patient_max_voice_clips) == (60, 2048, 20)


@pytest.mark.parametrize("name", ["stt_model", "llm_transliteration_model"])
def test_voice_model_settings_need_a_known_provider(monkeypatch, name):
    set_env(monkeypatch, **{name: "whisper-large-v3"})
    with pytest.raises(ValidationError, match=name):
        Settings()


@pytest.mark.parametrize(
    "name", ["stt_timeout_seconds", "voice_max_seconds", "voice_max_kilobytes", "patient_max_voice_clips"]
)
def test_voice_numbers_must_be_positive(monkeypatch, name):
    set_env(monkeypatch, **{name: "0"})
    with pytest.raises(ValidationError, match=name):
        Settings()


def test_intake_conversation_limit_defaults():
    settings = Settings()
    assert (settings.intake_max_patient_turns, settings.patient_max_messages) == (20, 30)


def test_model_setting_accepts_any_known_provider(monkeypatch):
    set_env(monkeypatch, llm_summary_model="groq:openai/gpt-oss-120b")
    assert Settings().llm_summary_model == "groq:openai/gpt-oss-120b"


@pytest.mark.parametrize("bad_choice", ["gpt-5.4-mini", "anthropic:some-model", "groq:", "groq: ", ":model"])
def test_model_setting_without_a_known_provider_is_rejected(monkeypatch, bad_choice):
    set_env(monkeypatch, llm_question_model=bad_choice)
    with pytest.raises(ValidationError, match="llm_question_model"):
        Settings()


def test_model_setting_error_never_shows_the_value(monkeypatch):
    set_env(monkeypatch, llm_question_model="anthropic:secret-looking-model")
    with pytest.raises(ValidationError) as error:
        Settings()
    assert "secret-looking-model" not in str(error.value)
