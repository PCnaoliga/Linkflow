import re

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    postgres_host: str = "127.0.0.1"
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_db: str = "linkflow"
    postgres_user: str = "linkflow"
    postgres_password: SecretStr = Field(min_length=1)

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


class TelegramSettings(Settings):
    telegram_bot_token: SecretStr
    telegram_chat_id: int = Field(lt=0)
    telegram_inbox_topic_id: int = Field(ge=1)
    telegram_topic_vagas_id: int | None = Field(default=None, ge=1)
    telegram_topic_tecnico_id: int | None = Field(default=None, ge=1)
    telegram_topic_livros_id: int | None = Field(default=None, ge=1)
    telegram_topic_diversos_id: int | None = Field(default=None, ge=1)

    @field_validator(
        "telegram_topic_vagas_id",
        "telegram_topic_tecnico_id",
        "telegram_topic_livros_id",
        "telegram_topic_diversos_id",
        mode="before",
    )
    @classmethod
    def allow_empty_topic(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("telegram_bot_token")
    @classmethod
    def validate_bot_token(cls, token: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[0-9]{5,16}:[A-Za-z0-9_-]{25,}", token.get_secret_value()):
            raise ValueError("Formato de token inválido.")
        return token


class EnrichmentSettings(Settings):
    gemini_enabled: bool = False
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}$")

    @field_validator("gemini_api_key", "gemini_model", mode="before")
    @classmethod
    def allow_empty_gemini_setting(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value


class ObsidianSettings(BaseSettings):
    model_config = Settings.model_config

    obsidian_vault_path: str | None = None
