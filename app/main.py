# app/main.py — API du service lexical Verbatile.
#
# /health vérifie la base et les extensions ; les routes publiques de lecture
# sont sous /v1 (app/routes.py), limitées en débit par adresse IP.
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app import __version__
from app.config import get_settings
from app.db import engine
from app.admin import router as admin_router
from app.ratelimit import RateLimitMiddleware
from app.routes import router

settings = get_settings()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("lexique")

if settings.SENTRY_DSN:
    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.APP_ENV,
        traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE,
    )

app = FastAPI(
    title="Verbatile Lexique",
    version=__version__,
    description="Base lexicale enrichie de Verbatile : définitions, formes, prononciation, données de jeu.",
)

# Ajouté en premier, donc à l'intérieur du CORS : un refus 429 garde ses en-têtes CORS.
# /v1/admin n'est pas limité : seul le backend du jeu l'appelle, avec la clé de service.
app.add_middleware(RateLimitMiddleware, per_minute=settings.RATE_LIMIT_PER_MINUTE)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins_list,
    allow_methods=["GET"],
    allow_headers=["Content-Type"],
)
app.include_router(router)
app.include_router(admin_router)   # /v1/admin : clé de service, appelé par le backend du jeu

REQUIRED_EXTENSIONS = ("pg_trgm", "unaccent")


@app.get("/health", tags=["Système"])
async def health():
    """État du service. `database` : ok, disabled (pas de DATABASE_URL) ou error."""
    result = {"status": "ok", "version": __version__, "env": settings.APP_ENV, "database": "disabled"}
    if engine is None:
        return result
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            rows = await conn.execute(text("SELECT extname FROM pg_extension"))
            installed = {r[0] for r in rows}
        result["database"] = "ok"
        result["extensions"] = {ext: ext in installed for ext in REQUIRED_EXTENSIONS}
    except Exception as exc:  # la base ne répond pas : le service le dit, sans planter
        logger.warning("Base indisponible : %s", exc)
        result["status"] = "degraded"
        result["database"] = "error"
    return result
