from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "cockroachdb+psycopg://root@localhost:26257/dims?sslmode=disable"
    db_pool_min_size: int = 2
    db_pool_max_size: int = 20
    db_max_retries: int = 8
    db_retry_base_delay_ms: int = 50

    jwt_secret: str = "dev-secret-change-me"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 480

    pod_name: str = "local-dev"

    @property
    def sqlalchemy_database_url(self) -> str:
        """Normalize Postgres-style DSNs to the CockroachDB + psycopg3 SQLAlchemy dialect."""
        url = self.database_url.strip()
        if url.startswith("postgresql://"):
            return "cockroachdb+psycopg://" + url[len("postgresql://"):]
        if url.startswith("postgres://"):
            return "cockroachdb+psycopg://" + url[len("postgres://"):]
        if url.startswith("cockroachdb://"):
            return "cockroachdb+psycopg://" + url[len("cockroachdb://"):]
        return url


settings = Settings()
