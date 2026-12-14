"""FastAPI dependency injection helpers."""

from collections.abc import Iterator

from fastapi import Depends
from sqlalchemy.orm import Session

from app.infrastructure.config import Settings, get_settings
from app.infrastructure.db import get_db_session


def get_db(settings: Settings = Depends(get_settings)) -> Iterator[Session]:
    """Provide a scoped SQLAlchemy session per API request."""
    yield from get_db_session(settings)
