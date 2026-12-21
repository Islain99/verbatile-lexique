# app/admin.py — routes d'administration /v1/admin (phase 7).
#
# Appelées uniquement par le backend du jeu (jamais par un navigateur), avec
# l'en-tête X-Service-Key = LEXICON_SERVICE_KEY. Le backend vérifie que
# l'utilisateur est administrateur et transmet son nom dans X-Admin-User,
# inscrit au journal editorial_changes.
#
# Travail humain protégé : un lemme modifié passe à « corrected », un lemme
# créé est « written », un lien ajouté à la main a la méthode « manual ».
# Le pipeline d'import ne touche jamais à ces trois cas.
import asyncio
import hmac
import json
import os
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app import ai_drafts
from app.config import get_settings
from app.routes import Lang, get_session
from app.text import game_key

ADMIN_PAGE_SIZE = 50
MAX_GENERATE = 10              # brouillons par appel (le délai d'une requête HTTP reste raisonnable)
AI_CONCURRENCY = 4
VERBATILE_SOURCE = {
    "code": "verbatile-redaction", "version": "1", "name": "Rédaction Verbatile (relue par l'équipe)",
    "license": "CC BY-SA 4.0", "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
}


async def require_service_key(x_service_key: str = Header(default="")) -> None:
    key = get_settings().LEXICON_SERVICE_KEY
    if not key:
        raise HTTPException(503, "Administration fermée : LEXICON_SERVICE_KEY n'est pas définie.")
    if not hmac.compare_digest(x_service_key.encode(), key.encode()):
        raise HTTPException(401, "Clé de service invalide.")


def admin_user(x_admin_user: str = Header(default="admin")) -> str:
    return (x_admin_user or "admin").strip()[:120] or "admin"


router = APIRouter(prefix="/v1/admin", tags=["Administration"], dependencies=[Depends(require_service_key)])


# ── Schémas ────────────────────────────────────────────────────────────────

class SenseIn(BaseModel):
    id: Optional[int] = None                      # absent = nouveau sens
    definition: str = Field(min_length=2, max_length=1000)
    tags: List[str] = []
    topics: List[str] = []


class LemmaUpdate(BaseModel):
    gender: Optional[str] = None
    senses: Optional[List[SenseIn]] = None        # absent = sens inchangés ; liste = nouvel ensemble publié
    pronunciations: Optional[List[str]] = None
    reason: Optional[str] = Field(None, max_length=500)


class LemmaCreate(BaseModel):
    lemma: str = Field(min_length=1, max_length=64)
    pos: str = Field(min_length=2, max_length=24)
    gender: Optional[str] = None
    definitions: List[str] = Field(min_length=1, max_length=10)
    forms: List[str] = []                         # formes jouables à relier (graphie libre)
    features: List[str] = []
    pronunciations: List[str] = []
    reason: Optional[str] = Field(None, max_length=500)


class LinkIn(BaseModel):
    form: str
    lemma_id: int
    features: List[str] = []


class GenerateIn(BaseModel):
    forms: List[str] = []                         # vide = prochaines orphelines sans brouillon
    limit: int = Field(5, ge=1, le=MAX_GENERATE)


class ApproveIn(BaseModel):
    """Valeurs relues ; un champ absent reprend la proposition de l'IA."""
    lemma: Optional[str] = None
    pos: Optional[str] = None
    gender: Optional[str] = None
    definitions: Optional[List[str]] = None
    features: Optional[List[str]] = None
    note: Optional[str] = Field(None, max_length=500)


class RejectIn(BaseModel):
    note: Optional[str] = Field(None, max_length=500)


# ── Outils ─────────────────────────────────────────────────────────────────

def _key_or_422(word: str) -> str:
    key = game_key(word or "")
    if not key or len(key) > 32:
        raise HTTPException(422, "Lettres de A à Z seulement (accents acceptés).")
    return key


async def _one(session: AsyncSession, sql: str, params: dict):
    return (await session.execute(text(sql), params)).mappings().first()


async def _all(session: AsyncSession, sql: str, params: dict):
    return (await session.execute(text(sql), params)).mappings().all()


async def _log(session, table: str, row_id: int, before, after, author: str, reason: Optional[str]) -> None:
    await session.execute(text(
        "INSERT INTO editorial_changes (table_name, row_id, before, after, author, reason) "
        "VALUES (:t, :r, CAST(:b AS jsonb), CAST(:a AS jsonb), :u, :why)"),
        {"t": table, "r": row_id, "b": json.dumps(before, ensure_ascii=False, default=str) if before else None,
         "a": json.dumps(after, ensure_ascii=False, default=str) if after else None, "u": author, "why": reason})


async def _verbatile_source(session) -> int:
    s = VERBATILE_SOURCE
    return (await session.execute(text(
        "INSERT INTO sources (code, name, license, license_url, version) VALUES (:c, :n, :l, :u, :v) "
        "ON CONFLICT (code, version) DO UPDATE SET name = EXCLUDED.name RETURNING id"),
        {"c": s["code"], "n": s["name"], "l": s["license"], "u": s["license_url"], "v": s["version"]})).scalar_one()


async def _game_form(session, lang: str, form: str):
    key = _key_or_422(form)
    g = await _one(session, "SELECT id, form FROM game_forms WHERE language = :l AND form = :f AND in_game_list",
                   {"l": lang, "f": key})
    if not g:
        raise HTTPException(404, f"{key} n'est pas dans la liste du jeu.")
    return g


async def _snapshot(session, lemma_id: int) -> Optional[dict]:
    lem = await _one(session, "SELECT id, language, lemma, pos, gender, status FROM lemmas WHERE id = :id",
                     {"id": lemma_id})
    if not lem:
        return None
    senses = await _all(session,
                        "SELECT id, rank, definition, tags, topics, origin, status, reviewed_by FROM senses "
                        "WHERE lemma_id = :id ORDER BY rank", {"id": lemma_id})
    prons = await _all(session, "SELECT ipa FROM pronunciations WHERE lemma_id = :id ORDER BY id", {"id": lemma_id})
    return {**dict(lem), "senses": [{**dict(s), "tags": list(s["tags"] or []), "topics": list(s["topics"] or [])}
                                    for s in senses],
            "pronunciations": [p["ipa"] for p in prons]}


async def _add_senses(session, lemma_id: int, definitions: List[str], origin: str, author: str,
                      source_id: Optional[int]) -> None:
    start = (await session.execute(text("SELECT coalesce(max(rank), 0) FROM senses WHERE lemma_id = :id"),
                                   {"id": lemma_id})).scalar_one()
    for i, d in enumerate(definitions, start=1):
        await session.execute(text(
            "INSERT INTO senses (lemma_id, rank, definition, tags, topics, origin, status, source_id, "
            "reviewed_by, reviewed_at) VALUES (:l, :r, :d, '{}', '{}', :o, 'published', :s, :u, now())"),
            {"l": lemma_id, "r": start + i, "d": d.strip(), "o": origin, "s": source_id, "u": author})


async def _link(session, game_form_id: int, lemma_id: int, features: List[str]) -> None:
    await session.execute(text(
        "INSERT INTO inflections (game_form_id, lemma_id, method, features) "
        "VALUES (:g, :l, 'manual', CAST(:f AS jsonb)) ON CONFLICT (game_form_id, lemma_id) DO NOTHING"),
        {"g": game_form_id, "l": lemma_id, "f": json.dumps(features)})


def _clean_definitions(defs: List[str]) -> List[str]:
    out = [d.strip() for d in defs if d and d.strip()]
    if not out:
        raise HTTPException(422, "Au moins une définition.")
    if any(len(d) > 1000 for d in out):
        raise HTTPException(422, "Définition trop longue (1 000 caractères au plus).")
    return out


# ── Tableau de bord : rapport et orphelines ────────────────────────────────

@router.get("/{lang}/report")
async def report(lang: Lang, session: AsyncSession = Depends(get_session)):
    """Rapport de qualité : versions, statuts des lemmes, orphelines, brouillons, dernières modifications."""
    versions = await _all(session,
                          "SELECT number, status, created_at, published_at, stats->>'linked_pct' AS linked_pct "
                          "FROM dataset_versions WHERE language = :l ORDER BY number DESC LIMIT 5", {"l": lang})
    statuses = await _all(session, "SELECT status, count(*) AS n FROM lemmas WHERE language = :l GROUP BY status",
                          {"l": lang})
    orphans = (await session.execute(text(
        "SELECT count(*) FROM game_forms g WHERE g.language = :l AND g.in_game_list "
        "AND NOT EXISTS (SELECT 1 FROM inflections i WHERE i.game_form_id = g.id)"), {"l": lang})).scalar_one()
    forms = (await session.execute(text(
        "SELECT count(*) FROM game_forms WHERE language = :l AND in_game_list"), {"l": lang})).scalar_one()
    drafts = await _all(session, "SELECT status, count(*) AS n FROM definition_drafts WHERE language = :l "
                                 "GROUP BY status", {"l": lang})
    changes = await _all(session,
                         "SELECT c.id, c.table_name, c.row_id, c.author, c.reason, c.created_at, "
                         "coalesce(c.after->>'lemma', c.before->>'lemma', c.after->>'form') AS label "
                         "FROM editorial_changes c ORDER BY c.id DESC LIMIT 20", {})
    return {
        "language": lang,
        "game_forms": forms,
        "orphans": orphans,
        "linked_pct": round(100.0 * (forms - orphans) / forms, 2) if forms else None,
        "lemmas_by_status": {r["status"]: r["n"] for r in statuses},
        "drafts_by_status": {r["status"]: r["n"] for r in drafts},
        "versions": [dict(v) for v in versions],
        "recent_changes": [dict(c) for c in changes],
    }


@router.get("/{lang}/orphans")
async def orphans(
    lang: Lang,
    q: Optional[str] = Query(None, max_length=32, description="Début de la forme"),
    length: Optional[int] = Query(None, ge=2, le=15),
    without_draft: bool = False,
    page: int = Query(1, ge=1, le=10_000),
    session: AsyncSession = Depends(get_session),
):
    """Formes jouables sans lemme, avec le brouillon IA en cours s'il y en a un."""
    where = ("g.language = :l AND g.in_game_list "
             "AND NOT EXISTS (SELECT 1 FROM inflections i WHERE i.game_form_id = g.id)")
    params: Dict[str, Any] = {"l": lang}
    if q:
        where += " AND g.form LIKE :p"
        params["p"] = _key_or_422(q) + "%"
    if length:
        where += " AND g.length = :n"
        params["n"] = length
    if without_draft:
        where += (" AND NOT EXISTS (SELECT 1 FROM definition_drafts d WHERE d.language = g.language "
                  "AND d.form = g.form AND d.status IN ('pending', 'rejected'))")
    total = (await session.execute(text(f"SELECT count(*) FROM game_forms g WHERE {where}"), params)).scalar_one()
    rows = await _all(session,
                      f"SELECT g.form, g.length, g.points, d.id AS draft_id, d.status AS draft_status "
                      f"FROM game_forms g LEFT JOIN LATERAL (SELECT id, status FROM definition_drafts d "
                      f"  WHERE d.language = g.language AND d.form = g.form ORDER BY d.id DESC LIMIT 1) d ON true "
                      f"WHERE {where} ORDER BY g.length, g.form LIMIT :lim OFFSET :off",
                      {**params, "lim": ADMIN_PAGE_SIZE, "off": (page - 1) * ADMIN_PAGE_SIZE})
    return {"page": page, "page_size": ADMIN_PAGE_SIZE, "total": total,
            "forms": [{"form": r["form"], "length": r["length"], "points": r["points"],
                       "draft": {"id": r["draft_id"], "status": r["draft_status"]} if r["draft_id"] else None}
                      for r in rows]}


# ── Lemmes : lecture, recherche, correction, création ──────────────────────

@router.get("/{lang}/lemmas")
async def find_lemmas(lang: Lang, q: str = Query(..., min_length=1, max_length=32),
                      session: AsyncSession = Depends(get_session)):
    """Lemmes dont la graphie de jeu commence par q (pour relier une orpheline à un lemme existant)."""
    rows = await _all(session,
                      "SELECT id, lemma, pos, gender, status FROM lemmas WHERE language = :l AND lemma_key LIKE :p "
                      "ORDER BY length(lemma_key), frequency_per_million DESC NULLS LAST, lemma LIMIT 30",
                      {"l": lang, "p": _key_or_422(q) + "%"})
    return {"lemmas": [dict(r) for r in rows]}


@router.get("/{lang}/lemmas/{lemma_id}")
async def get_lemma(lang: Lang, lemma_id: int, session: AsyncSession = Depends(get_session)):
    """Fiche complète, y compris les sens non publiés, le statut et les formes reliées."""
    snap = await _snapshot(session, lemma_id)
    if not snap or snap["language"] != lang:
        raise HTTPException(404, "Fiche introuvable.")
    forms = await _all(session,
                       "SELECT g.form, i.method, i.features FROM inflections i "
                       "JOIN game_forms g ON g.id = i.game_form_id WHERE i.lemma_id = :id "
                       "ORDER BY g.length, g.form LIMIT 300", {"id": lemma_id})
    history = await _all(session,
                         "SELECT id, author, reason, created_at FROM editorial_changes "
                         "WHERE table_name = 'lemmas' AND row_id = :id ORDER BY id DESC LIMIT 20", {"id": lemma_id})
    return {**snap, "forms": [dict(f) for f in forms], "history": [dict(h) for h in history]}


@router.put("/{lang}/lemmas/{lemma_id}")
async def update_lemma(lang: Lang, lemma_id: int, body: LemmaUpdate, author: str = Depends(admin_user),
                       session: AsyncSession = Depends(get_session)):
    """Corrige une fiche. Un lemme importé passe à « corrected » : les imports suivants ne le modifient plus."""
    before = await _snapshot(session, lemma_id)
    if not before or before["language"] != lang:
        raise HTTPException(404, "Fiche introuvable.")
    fields = body.model_fields_set
    new_status = "written" if before["status"] == "written" else "corrected"
    await session.execute(text(
        "UPDATE lemmas SET status = :s, updated_at = now()"
        + (", gender = :g" if "gender" in fields else "") + " WHERE id = :id"),
        {"s": new_status, "g": body.gender or None, "id": lemma_id})

    if body.senses is not None:
        current = {s["id"]: s for s in before["senses"]}
        published = {i for i, s in current.items() if s["status"] == "published"}
        keep: List[int] = []
        for s in body.senses:
            d = s.definition.strip()
            if s.id is None:
                start = (await session.execute(text(
                    "SELECT coalesce(max(rank), 0) + 1 FROM senses WHERE lemma_id = :id"), {"id": lemma_id})).scalar_one()
                new_id = (await session.execute(text(
                    "INSERT INTO senses (lemma_id, rank, definition, tags, topics, origin, status, "
                    "reviewed_by, reviewed_at) VALUES (:l, :r, :d, :t, :p, 'human', 'published', :u, now()) "
                    "RETURNING id"),
                    {"l": lemma_id, "r": start, "d": d, "t": s.tags, "p": s.topics, "u": author})).scalar_one()
                keep.append(new_id)
                continue
            old = current.get(s.id)
            if not old:
                raise HTTPException(422, f"Le sens {s.id} n'appartient pas à cette fiche.")
            changed = (d != old["definition"] or s.tags != old["tags"] or s.topics != old["topics"])
            await session.execute(text(
                "UPDATE senses SET definition = :d, tags = :t, topics = :p, status = 'published', "
                "origin = CASE WHEN :c THEN 'human' ELSE origin END, reviewed_by = :u, reviewed_at = now() "
                "WHERE id = :id"),
                {"d": d, "t": s.tags, "p": s.topics, "c": changed, "u": author, "id": s.id})
            keep.append(s.id)
        # Sens publiés retirés de la liste : supprimés (leurs exemples suivent)
        removed = sorted(published - set(keep))
        if removed:
            await session.execute(text("DELETE FROM senses WHERE id = ANY(:ids)"), {"ids": removed})
        # Rangs : l'ordre de la liste, puis les sens non publiés
        others = [s["id"] for s in before["senses"] if s["id"] not in keep and s["id"] not in removed]
        order = keep + others
        await session.execute(text("UPDATE senses SET rank = rank + 10000 WHERE lemma_id = :id"), {"id": lemma_id})
        for rank, sid in enumerate(order, start=1):
            await session.execute(text("UPDATE senses SET rank = :r WHERE id = :id"), {"r": rank, "id": sid})

    if body.pronunciations is not None:
        await session.execute(text("DELETE FROM pronunciations WHERE lemma_id = :id"), {"id": lemma_id})
        for ipa in dict.fromkeys(p.strip() for p in body.pronunciations if p.strip()):
            await session.execute(text(
                "INSERT INTO pronunciations (lemma_id, ipa) VALUES (:id, :ipa)"), {"id": lemma_id, "ipa": ipa[:80]})

    after = await _snapshot(session, lemma_id)
    await _log(session, "lemmas", lemma_id, before, after, author, body.reason)
    await session.commit()
    return after


@router.post("/{lang}/lemmas", status_code=201)
async def create_lemma(lang: Lang, body: LemmaCreate, author: str = Depends(admin_user),
                       session: AsyncSession = Depends(get_session)):
    """Rédige une fiche absente des sources (statut « written ») et la relie aux formes données."""
    key = _key_or_422(body.lemma)
    exists = await _one(session, "SELECT id FROM lemmas WHERE language = :l AND lemma = :m AND pos = :p",
                        {"l": lang, "m": body.lemma.strip(), "p": body.pos})
    if exists:
        raise HTTPException(409, f"Cette fiche existe déjà (n° {exists['id']}).")
    defs = _clean_definitions(body.definitions)
    games = [await _game_form(session, lang, f) for f in body.forms]
    source_id = await _verbatile_source(session)
    lemma_id = (await session.execute(text(
        "INSERT INTO lemmas (language, lemma, lemma_key, pos, gender, status, source_id) "
        "VALUES (:l, :m, :k, :p, :g, 'written', :s) RETURNING id"),
        {"l": lang, "m": body.lemma.strip(), "k": key, "p": body.pos, "g": body.gender or None,
         "s": source_id})).scalar_one()
    await _add_senses(session, lemma_id, defs, "human", author, source_id)
    for ipa in dict.fromkeys(p.strip() for p in body.pronunciations if p.strip()):
        await session.execute(text("INSERT INTO pronunciations (lemma_id, ipa) VALUES (:id, :ipa)"),
                              {"id": lemma_id, "ipa": ipa[:80]})
    for g in games:
        await _link(session, g["id"], lemma_id, body.features)
    after = await _snapshot(session, lemma_id)
    await _log(session, "lemmas", lemma_id, None, {**after, "forms": [g["form"] for g in games]}, author, body.reason)
    await session.commit()
    return after


# ── Liens forme → lemme ajoutés à la main ──────────────────────────────────

@router.post("/{lang}/links", status_code=201)
async def add_link(lang: Lang, body: LinkIn, author: str = Depends(admin_user),
                   session: AsyncSession = Depends(get_session)):
    """Relie une forme jouable à un lemme existant (méthode « manual », gardée par les imports)."""
    g = await _game_form(session, lang, body.form)
    lem = await _one(session, "SELECT id, lemma, pos FROM lemmas WHERE id = :id AND language = :l",
                     {"id": body.lemma_id, "l": lang})
    if not lem:
        raise HTTPException(404, "Fiche introuvable.")
    # Un lien importé devient manuel : il survit aux imports suivants
    await session.execute(text(
        "INSERT INTO inflections (game_form_id, lemma_id, method, features) "
        "VALUES (:g, :l, 'manual', CAST(:f AS jsonb)) ON CONFLICT (game_form_id, lemma_id) "
        "DO UPDATE SET method = 'manual', features = EXCLUDED.features"),
        {"g": g["id"], "l": lem["id"], "f": json.dumps(body.features)})
    await _log(session, "inflections", g["id"], None,
               {"form": g["form"], "lemma": lem["lemma"], "pos": lem["pos"], "features": body.features},
               author, None)
    await session.commit()
    return {"form": g["form"], "lemma_id": lem["id"], "method": "manual"}


@router.delete("/{lang}/links")
async def delete_link(lang: Lang, form: str, lemma_id: int, author: str = Depends(admin_user),
                      session: AsyncSession = Depends(get_session)):
    """Retire un lien ajouté à la main (un lien importé reviendrait au prochain import)."""
    g = await _game_form(session, lang, form)
    gone = (await session.execute(text(
        "DELETE FROM inflections WHERE game_form_id = :g AND lemma_id = :l AND method = 'manual' RETURNING id"),
        {"g": g["id"], "l": lemma_id})).first()
    if not gone:
        raise HTTPException(404, "Aucun lien manuel entre cette forme et cette fiche.")
    await _log(session, "inflections", g["id"], {"form": g["form"], "lemma_id": lemma_id}, None, author, None)
    await session.commit()
    return {"deleted": True}


# ── Brouillons IA ──────────────────────────────────────────────────────────

def _draft_out(r) -> dict:
    return {"id": r["id"], "form": r["form"], "status": r["status"], "proposal": r["proposal"],
            "model": r["model"], "created_at": r["created_at"], "reviewed_by": r["reviewed_by"],
            "reviewed_at": r["reviewed_at"], "review_note": r["review_note"], "lemma_id": r["lemma_id"]}


async def _hints(session, lang: str, form: str) -> List[str]:
    stem = form[:max(3, len(form) - 3)]
    rows = await _all(session,
                      "SELECT lemma, pos FROM lemmas WHERE language = :l AND lemma_key LIKE :p "
                      "ORDER BY frequency_per_million DESC NULLS LAST LIMIT 6", {"l": lang, "p": stem + "%"})
    return [f"{r['lemma']} ({r['pos']})" for r in rows]


@router.post("/{lang}/drafts/generate")
async def generate_drafts(lang: Lang, body: GenerateIn, session: AsyncSession = Depends(get_session)):
    """Fait rédiger par Claude des brouillons pour des orphelines. Rien n'est publié avant relecture."""
    if ai_drafts._client is None and not os.getenv("ANTHROPIC_API_KEY"):
        raise HTTPException(503, "Brouillons IA indisponibles : ANTHROPIC_API_KEY n'est pas définie.")
    no_draft = ("NOT EXISTS (SELECT 1 FROM definition_drafts d WHERE d.language = g.language "
                "AND d.form = g.form AND d.status IN ('pending', 'rejected'))")
    orphan = ("g.language = :l AND g.in_game_list "
              "AND NOT EXISTS (SELECT 1 FROM inflections i WHERE i.game_form_id = g.id)")
    if body.forms:
        keys = list(dict.fromkeys(_key_or_422(f) for f in body.forms))[:body.limit]
        rows = await _all(session, f"SELECT g.form FROM game_forms g WHERE {orphan} AND {no_draft} "
                                   f"AND g.form = ANY(:f) ORDER BY g.form", {"l": lang, "f": keys})
    else:
        rows = await _all(session, f"SELECT g.form FROM game_forms g WHERE {orphan} AND {no_draft} "
                                   f"ORDER BY g.length, g.form LIMIT :n", {"l": lang, "n": body.limit})
    forms = [r["form"] for r in rows]
    hints = {f: await _hints(session, lang, f) for f in forms}

    sem = asyncio.Semaphore(AI_CONCURRENCY)

    async def one(form: str):
        async with sem:
            try:
                return form, await ai_drafts.draft_for(lang, form, hints[form]), None
            except ai_drafts.DraftError as exc:
                return form, None, str(exc)
            except Exception as exc:          # API indisponible, quota… : noté, les autres continuent
                ai_drafts.logger.warning("Brouillon %s %s : %s", lang, form, exc)
                return form, None, f"Erreur de l'API : {type(exc).__name__}"

    results = await asyncio.gather(*(one(f) for f in forms))
    created, failed = [], []
    for form, res, err in results:
        if res is None:
            await session.execute(text(
                "INSERT INTO definition_drafts (language, form, status, proposal, review_note) "
                "VALUES (:l, :f, 'failed', '{}'::jsonb, :e)"), {"l": lang, "f": form, "e": err})
            failed.append({"form": form, "error": err})
            continue
        proposal, model, usage = res
        row = (await session.execute(text(
            "INSERT INTO definition_drafts (language, form, status, proposal, model, usage) "
            "VALUES (:l, :f, 'pending', CAST(:p AS jsonb), :m, CAST(:u AS jsonb)) "
            "RETURNING id, form, status, proposal, model, created_at, reviewed_by, reviewed_at, "
            "review_note, lemma_id"),
            {"l": lang, "f": form, "p": proposal.model_dump_json(), "m": model,
             "u": json.dumps(usage)})).mappings().first()
        created.append(_draft_out(row))
    await session.commit()
    return {"created": created, "failed": failed}


@router.get("/{lang}/drafts")
async def list_drafts(lang: Lang, status: Literal["pending", "approved", "rejected", "failed"] = "pending",
                      page: int = Query(1, ge=1, le=10_000), session: AsyncSession = Depends(get_session)):
    total = (await session.execute(text(
        "SELECT count(*) FROM definition_drafts WHERE language = :l AND status = :s"),
        {"l": lang, "s": status})).scalar_one()
    rows = await _all(session,
                      "SELECT * FROM definition_drafts WHERE language = :l AND status = :s "
                      "ORDER BY id DESC LIMIT :lim OFFSET :off",
                      {"l": lang, "s": status, "lim": ADMIN_PAGE_SIZE, "off": (page - 1) * ADMIN_PAGE_SIZE})
    return {"page": page, "page_size": ADMIN_PAGE_SIZE, "total": total, "drafts": [_draft_out(r) for r in rows]}


async def _pending_draft(session, draft_id: int):
    d = await _one(session, "SELECT * FROM definition_drafts WHERE id = :id FOR UPDATE", {"id": draft_id})
    if not d:
        raise HTTPException(404, "Brouillon introuvable.")
    if d["status"] != "pending":
        raise HTTPException(409, f"Brouillon déjà traité ({d['status']}).")
    return d


@router.post("/drafts/{draft_id}/approve")
async def approve_draft(draft_id: int, body: ApproveIn, author: str = Depends(admin_user),
                        session: AsyncSession = Depends(get_session)):
    """Publie un brouillon relu : relie la forme au lemme (existant ou créé « written »)."""
    d = await _pending_draft(session, draft_id)
    p = dict(d["proposal"] or {})
    values = {k: getattr(body, k) if getattr(body, k) is not None else p.get(k)
              for k in ("lemma", "pos", "gender", "definitions", "features")}
    if not values["lemma"] or not values["pos"]:
        raise HTTPException(422, "Lemme et nature obligatoires.")
    lemma_text = values["lemma"].strip()
    key = _key_or_422(lemma_text)
    defs = _clean_definitions(values["definitions"] or [])
    g = await _game_form(session, d["language"], d["form"])
    source_id = await _verbatile_source(session)
    lem = await _one(session, "SELECT id, status FROM lemmas WHERE language = :l AND lemma = :m AND pos = :p",
                     {"l": d["language"], "m": lemma_text, "p": values["pos"]})
    if lem:
        lemma_id = lem["id"]
        has_defs = (await session.execute(text(
            "SELECT count(*) FROM senses WHERE lemma_id = :id AND status = 'published'"),
            {"id": lemma_id})).scalar_one()
        if not has_defs:
            await _add_senses(session, lemma_id, defs, "ai_draft", author, source_id)
            await session.execute(text(
                "UPDATE lemmas SET status = CASE WHEN status = 'written' THEN 'written' ELSE 'corrected' END "
                "WHERE id = :id"), {"id": lemma_id})
    else:
        lemma_id = (await session.execute(text(
            "INSERT INTO lemmas (language, lemma, lemma_key, pos, gender, status, source_id) "
            "VALUES (:l, :m, :k, :p, :g, 'written', :s) RETURNING id"),
            {"l": d["language"], "m": lemma_text, "k": key, "p": values["pos"],
             "g": values["gender"] or None, "s": source_id})).scalar_one()
        await _add_senses(session, lemma_id, defs, "ai_draft", author, source_id)
    await _link(session, g["id"], lemma_id, values["features"] or [])
    await session.execute(text(
        "UPDATE definition_drafts SET status = 'approved', reviewed_by = :u, reviewed_at = now(), "
        "review_note = :n, lemma_id = :lid WHERE id = :id"),
        {"u": author, "n": body.note, "lid": lemma_id, "id": draft_id})
    after = await _snapshot(session, lemma_id)
    await _log(session, "lemmas", lemma_id, None, {**after, "form": d["form"], "draft_id": draft_id,
                                                   "linked_existing": bool(lem)}, author, body.note)
    await session.commit()
    return {"draft_id": draft_id, "lemma_id": lemma_id, "linked_existing": bool(lem), "lemma": after}


@router.post("/drafts/{draft_id}/reject")
async def reject_draft(draft_id: int, body: RejectIn, author: str = Depends(admin_user),
                       session: AsyncSession = Depends(get_session)):
    """Écarte un brouillon. La forme reste orpheline ; elle ne sera pas reproposée automatiquement."""
    await _pending_draft(session, draft_id)
    await session.execute(text(
        "UPDATE definition_drafts SET status = 'rejected', reviewed_by = :u, reviewed_at = now(), "
        "review_note = :n WHERE id = :id"), {"u": author, "n": body.note, "id": draft_id})
    await session.commit()
    return {"draft_id": draft_id, "status": "rejected"}
