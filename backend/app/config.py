"""All app settings live here. Other files call get_settings() and never read env variables directly."""

from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Self

from cryptography.fernet import Fernet
from pydantic import Field, NonNegativeInt, PositiveInt, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PLACEHOLDER = "change-me"  # the dummy value used in .env.example
MIN_JWT_SECRET_LENGTH = 32  # shorter secrets are easier to guess
LLM_PROVIDERS = frozenset({"groq", "openai"})  # companies whose language models the app can call


class AppEnv(StrEnum):
    """Where the app is running."""

    DEVELOPMENT = "development"
    PRODUCTION = "production"


class Settings(BaseSettings):
    """Each field is filled from the environment variable with the same name (jwt_secret <- JWT_SECRET)."""

    model_config = SettingsConfigDict(
        env_ignore_empty=True,  # treat "KEY=" (empty) as not set
        hide_input_in_errors=True,  # never print setting values in error messages
    )

    # App
    app_env: AppEnv = AppEnv.DEVELOPMENT
    frontend_origin: str

    # Security
    jwt_secret: SecretStr
    jwt_expire_minutes: PositiveInt = 30  # a token dies after this long; renewing it gives a fresh one
    session_max_hours: PositiveInt = 10  # renewals stop this long after login, so everyone logs in again
    encryption_key: SecretStr

    # Clinic rules
    appointment_default_minutes: PositiveInt = 15  # used when an appointment is booked without a length
    intake_link_hours: PositiveInt = 24  # how long a patient's intake link works

    # Login protection
    login_max_failures: PositiveInt = 5  # failed logins for one email, within the window, before it is locked
    login_lock_minutes: PositiveInt = 15  # how long a locked email must wait
    login_ip_max_attempts: PositiveInt = 50  # login attempts allowed from one IP address per window
    login_window_minutes: PositiveInt = 15  # the counting window for both limits above

    # Patient link protection
    patient_max_requests: PositiveInt = 300  # requests allowed for one intake per window
    patient_ip_max_bad_links: PositiveInt = 30  # unknown or closed links allowed from one IP address per window
    patient_window_minutes: PositiveInt = 15  # the counting window for both limits above

    # Hosting proxy: how many proxies add the caller's address to X-Forwarded-For (0 = no proxy, header ignored)
    trusted_proxy_count: NonNegativeInt = 0

    # Databases (these URLs contain passwords, so they are secrets too)
    database_url: SecretStr
    redis_url: SecretStr

    # First admin (only the seed script needs these)
    admin_email: str | None = None
    admin_password: SecretStr | None = None

    # AI services (optional, so the API can run without them)
    openai_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    pinecone_api_key: SecretStr | None = None

    # Guideline search (Pinecone)
    pinecone_index: str = "clinic-guidelines"
    pinecone_namespace: str = "guidelines-development"  # one namespace per environment inside the same index
    pinecone_cloud: str = "aws"  # where a missing index is created
    pinecone_region: str = "us-east-1"
    pinecone_timeout_seconds: PositiveInt = 5  # longest wait for one Pinecone call before giving up
    retrieval_top_k: PositiveInt = 3  # guideline pieces returned per search
    retrieval_min_score: Annotated[float, Field(ge=0, le=1)] = 0.83  # e5 scores: on-topic about 0.86+, unrelated about 0.79-
    retrieval_cache_hours: PositiveInt = 24  # how long a search result is reused from Redis

    # Language models, one per job, written "<provider>:<model>" (provider: groq or openai)
    llm_emergency_model: str = "groq:openai/gpt-oss-20b"  # small and fast: runs on every patient answer
    llm_extraction_model: str = "groq:openai/gpt-oss-20b"
    llm_question_model: str = "groq:openai/gpt-oss-120b"  # larger: writes what the patient reads, in Urdu too
    llm_summary_model: str = "openai:gpt-5.4-mini"  # strongest: runs once per intake
    llm_transliteration_model: str = "groq:openai/gpt-oss-20b"  # small and fast: Urdu script -> Roman Urdu
    llm_timeout_seconds: PositiveInt = 8  # longest wait for one model reply before giving up
    llm_summary_timeout_seconds: PositiveInt = 25  # the summary is longer, so it may take longer

    # Spoken answers (speech-to-text). Audio is never stored: only the text it becomes.
    stt_model: str = "openai:gpt-4o-transcribe"  # "<provider>:<model>", same form as the language models
    stt_timeout_seconds: PositiveInt = 20  # longest wait for one transcription before giving up
    voice_max_seconds: PositiveInt = 60  # the longest clip accepted (one spoken answer)
    voice_max_kilobytes: PositiveInt = 2048  # the largest upload accepted (60 s of 16 kHz mono WAV is about 1900 KB)
    patient_max_voice_clips: PositiveInt = 20  # clips one intake may send per patient window

    # Intake conversation limits (each patient message costs model calls)
    intake_max_patient_turns: PositiveInt = 20  # the intake ends after this many patient messages
    patient_max_messages: PositiveInt = 30  # messages allowed for one intake per patient window

    # LangSmith tracing (off by default; traces must never contain personal details)
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "clinic-voice-intake"

    @field_validator("frontend_origin")
    @classmethod
    def remove_trailing_slash(cls, origin: str) -> str:
        """Browsers send the origin without a trailing slash, so store it the same way."""
        return origin.rstrip("/")

    @field_validator(
        "llm_emergency_model",
        "llm_extraction_model",
        "llm_question_model",
        "llm_summary_model",
        "llm_transliteration_model",
        "stt_model",
    )
    @classmethod
    def check_model_choice(cls, choice: str) -> str:
        """Refuse a model setting without a known provider, so a typo stops the app at startup."""
        provider, separator, model = choice.partition(":")
        if not separator or provider not in LLM_PROVIDERS or not model.strip():
            raise ValueError(f"must look like '<provider>:<model>' with provider one of {sorted(LLM_PROVIDERS)}")
        return choice

    @field_validator("encryption_key")
    @classmethod
    def check_fernet_key(cls, key: SecretStr) -> SecretStr:
        """Refuse a key Fernet cannot use, so the app stops at startup instead of failing on the first save."""
        try:
            Fernet(key.get_secret_value())
        except ValueError:
            raise ValueError("encryption_key must be a valid Fernet key (32 url-safe base64-encoded bytes)") from None
        return key

    def find_placeholder_secrets(self) -> list[str]:
        """Return the names of secrets that still contain the placeholder text."""
        return [
            name
            for name, value in self
            if isinstance(value, SecretStr) and PLACEHOLDER in value.get_secret_value()
        ]

    def is_jwt_secret_too_short(self) -> bool:
        """Check if the JWT secret is shorter than the safe minimum."""
        return len(self.jwt_secret.get_secret_value()) < MIN_JWT_SECRET_LENGTH

    @model_validator(mode="after")
    def check_session_is_longer_than_token(self) -> Self:
        """A session must outlast a single token, otherwise the maximum session length means nothing."""
        if self.jwt_expire_minutes > self.session_max_hours * 60:
            raise ValueError("jwt_expire_minutes must not be longer than session_max_hours")
        return self

    @model_validator(mode="after")
    def check_production_secrets(self) -> Self:
        """In production, refuse to start with placeholder or weak secrets. Error messages show names, never values."""
        if self.app_env != AppEnv.PRODUCTION:
            return self
        problems = [f"{name} still contains '{PLACEHOLDER}'" for name in self.find_placeholder_secrets()]
        if self.is_jwt_secret_too_short():
            problems.append(f"jwt_secret must be at least {MIN_JWT_SECRET_LENGTH} characters")
        if problems:
            raise ValueError("Unsafe settings for production: " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    """Read the settings once, then reuse the same object."""
    return Settings()
