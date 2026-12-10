from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Environment variables override .env, so Docker Compose settings win over a local .env file.
    model_config = SettingsConfigDict(env_file=".env")

    mongo_url: str = "mongodb://localhost:27017"
    mongo_db: str = "cinema"

    redis_url: str = "redis://localhost:6379/0"

    clickhouse_host: str = "localhost"
    clickhouse_port: int = 8123
    clickhouse_user: str = "cinema"
    clickhouse_password: str = "cinema"
    clickhouse_db: str = "cinema"

    cors_origins: list[str] = ["http://localhost:5173"]

    session_ttl_seconds: int = 7 * 24 * 3600

    # Development only: an admin account created on startup if it doesn't exist yet.
    # Leave the email empty to skip it.
    dev_admin_email: str = "admin@example.com"
    dev_admin_password: str = "admin12345"


settings = Settings()
