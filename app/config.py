# app/config.py — réglages lus dans les variables d'environnement (Railway).
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


def async_database_url(url: str) -> str:
    """Railway fournit postgresql:// ; asyncpg attend postgresql+asyncpg://."""
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+asyncpg://", 1)
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_ENV: str = "development"
    # Fournie par Railway (service PostgreSQL relié). Vide = API sans base.
    DATABASE_URL: str = ""
    # Domaines autorisés à lire l'API depuis un navigateur (site Vercel, appli),
    # séparés par des virgules.
    ALLOWED_ORIGINS: str = "http://localhost:5173"
    # Clé partagée avec le backend du jeu pour les routes d'administration.
    # Vide = routes d'administration fermées.
    LEXICON_SERVICE_KEY: str = ""
    # Brouillons de fiches par IA (phase 7). La clé ANTHROPIC_API_KEY est lue
    # directement par le SDK ; absente = génération refusée (503).
    LEXICON_AI_MODEL: str = "claude-opus-5-5"
    LEXICON_AI_EFFORT: str = "medium"
    # Requêtes /v1 permises par adresse IP et par minute (0 = sans limite, pour les tests).
    RATE_LIMIT_PER_MINUTE: int = 60
    # Suivi des erreurs. Vide = désactivé.
    SENTRY_DSN: str = ""
    SENTRY_TRACES_SAMPLE_RATE: float = 0.1

    @property
    def origins_list(self) -> list[str]:
        return [o.strip() for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]

    @property
    def async_database_url(self) -> str:
        return async_database_url(self.DATABASE_URL)


@lru_cache
def get_settings() -> Settings:
    return Settings()
