# app/main.py — API du service lexical Verbatile.
#
# Phase 2 : squelette déployable. /health vérifie la base et les extensions ;
# les routes de lecture (/v1/…) arrivent à la phase 4.
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app import __version__
from app.config import get_settings
from app.db import engine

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

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins_list,
    allow_methods=["GET"],
    allow_headers=["Content-Type"],
)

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
