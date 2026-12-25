"""Compatibility exports; new code should import database access from backend.db."""

from backend.db import create_db_engine, create_session, get_engine

engine = get_engine()

__all__ = ["engine", "create_db_engine", "create_session", "get_engine"]
