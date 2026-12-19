# app/db.py — connexion asynchrone à PostgreSQL.
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    """Base des modèles SQLAlchemy (tables ajoutées à la phase 3)."""


_settings = get_settings()

engine: Optional[AsyncEngine] = (
    create_async_engine(_settings.async_database_url, pool_pre_ping=True, pool_size=5)
    if _settings.DATABASE_URL else None
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False) if engine else None
