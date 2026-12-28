from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="JOB_INTELLIGENCE_", extra="ignore")

    database_url: str = "postgresql+psycopg://job_intelligence:local-development-only@127.0.0.1:54329/job_intelligence"
    log_sql: bool = False
    api_token: str = ""
    ui_session_secret: str = ""
    ui_session_hours: int = 12
    ui_cookie_secure: bool = False
    bind_host: str = "127.0.0.1"
    bind_port: int = 8090
    google_spreadsheet_id: str = "1v7-tDkwyh24YK3BgReb7SO8igjP1QJw5u7iLMvqyahc"
    google_access_token: str = ""
    google_search_api_key: str = ""
    google_search_engine_id: str = ""
    email_enabled: bool = False
    email_to: str = "you@example.com"
    email_from: str = ""
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    telegram_enabled: bool = True
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
