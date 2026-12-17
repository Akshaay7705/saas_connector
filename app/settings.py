import os
from dataclasses import dataclass


def _cursor_overlap_seconds() -> int:
    value = int(os.getenv("CURSOR_OVERLAP_SECONDS", "60"))
    if value < 0:
        raise ValueError("CURSOR_OVERLAP_SECONDS cannot be negative")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv(
        "DATABASE_URL", "postgresql+psycopg://connector:connector@localhost:5432/connector"
    )
    cursor_overlap_seconds: int = _cursor_overlap_seconds()


settings = Settings()
