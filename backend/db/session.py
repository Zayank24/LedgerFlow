"""Database engine and session factories for backend code.

The API routers and transaction service use these helpers to share one lazily
created SQLAlchemy engine while keeping each request's work in its own session.
"""

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import URL, create_engine as sqlalchemy_create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session


load_dotenv(Path(__file__).resolve().parents[2] / ".env")

_engine: Engine | None = None


def create_db_engine(database_url: URL | str | None = None, **kwargs: Any) -> Engine:
    """Create an engine from an override URL or the configured PostgreSQL defaults."""
    if database_url is None:
        database_url = URL.create(
            drivername="postgresql+psycopg",
            username="ledgerflow",
            password=os.environ["POSTGRES_PASSWORD"],
            host="localhost",
            port=5432,
            database="ledgerflow",
        )

    kwargs.setdefault("pool_pre_ping", True)
    return sqlalchemy_create_engine(database_url, **kwargs)


def get_engine() -> Engine:
    """Return the process-wide engine, creating it on first use."""
    global _engine
    if _engine is None:
        _engine = create_db_engine()
    return _engine


def create_session() -> Session:
    """Create a new SQLAlchemy session bound to the shared engine."""
    return Session(get_engine())
