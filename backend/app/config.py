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

    elasticsearch_url: str = "http://localhost:9200"
    elasticsearch_index: str = "movies"
    # Longest wait for Elasticsearch before a search answers 503 or a movie save skips the index.
    elasticsearch_timeout_seconds: int = 3

    cors_origins: list[str] = ["http://localhost:5173"]

    session_ttl_seconds: int = 7 * 24 * 3600

    # Cinema days (the schedule's "date") follow this time zone. Times are stored in UTC.
    timezone: str = "Europe/Vilnius"
    # How long cached schedule and movie page responses live, if nothing clears them first.
    cache_ttl_seconds: int = 300
    # How long a seat hold lasts before the seat is free again (FR5).
    hold_ttl_seconds: int = 600
    # Longest wait for a ClickHouse answer before an event is dropped or a report answers 503.
    clickhouse_timeout_seconds: int = 10
    # Analytics reports are cached this long; new events show up after it runs out.
    report_cache_ttl_seconds: int = 60

    # Development only: an admin account created on startup if it doesn't exist yet.
    # Off unless set: docker-compose.yml and .env.example set it for local development,
    # so a deployment never gets an admin with a published password by accident.
    dev_admin_email: str = ""
    dev_admin_password: str = ""


settings = Settings()
