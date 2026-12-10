from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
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


settings = Settings()
