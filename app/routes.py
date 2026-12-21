# app/routes.py — routes publiques de lecture /v1 (phase 4).
#
# Règles :
#   - aucune route ne renvoie la liste du jeu en entier (liste ODS sous droits) :
#     résultats paginés, nombre de pages plafonné, limite de débit par IP ;
#   - seuls les sens « published » sont servis (les brouillons IA restent cachés) ;
#   - chaque fiche porte sa source et sa licence (CC BY-SA : attribution obligatoire).
import re
from typing import AsyncIterator, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app import db
from app.anagrams import MAX_EXACT_LETTERS, MAX_JOKERS, MAX_SUB_LETTERS, anagram_index
from app.text import game_key

router = APIRouter(prefix="/v1")

Lang = Literal["fr", "en"]
PAGE_SIZE = 50
MAX_PAGES = 20                 # au plus 1 000 résultats par recherche
SUMMARY_SENSES = 2             # définitions montrées dans le résumé d'un lemme
MAX_LEMMA_FORMS = 300          # formes jouables listées sur une fiche
CACHE = "public, max-age=3600"

DATA_LICENSE = {
    "name": "CC BY-SA 4.0",
    "url": "https://creativecommons.org/licenses/by-sa/4.0/",
    "notice": {
        "fr": "Les données lexicales de Verbatile sont diffusées sous licence CC BY-SA 4.0.",
        "en": "Verbatile lexical data is distributed under the CC BY-SA 4.0 license.",
    },
}


async def get_session() -> AsyncIterator[AsyncSession]:
    if db.SessionLocal is None:
        raise HTTPException(503, "Base de données non configurée.")
    async with db.SessionLocal() as session:
        yield session


# ── Schémas de réponse ─────────────────────────────────────────────────────

class SourceOut(BaseModel):
    name: str
    license: str
    license_url: Optional[str] = None
    url: Optional[str] = None          # page d'origine de la fiche (historique = auteurs)


class LemmaSummary(BaseModel):
    id: int
    lemma: str
    pos: str
    gender: Optional[str] = None
    frequency_per_million: Optional[float] = None
    ipa: Optional[str] = None
    definitions: List[str]
    method: Optional[str] = None       # comment la forme est reliée au lemme
    features: List[str] = []           # traits de la flexion : plural, imperfect…
    source: Optional[SourceOut] = None


class WordOut(BaseModel):
    form: str
    language: str
    valid: bool                        # présente dans la liste du jeu
    length: int
    points: Optional[int] = None
    front_hooks: str = ""
    back_hooks: str = ""
    lemmas: List[LemmaSummary]


class ExampleOut(BaseModel):
    text: str
    reference: Optional[str] = None


class SenseOut(BaseModel):
    id: int
    rank: int
    definition: str
    tags: List[str]
    topics: List[str]
    origin: str
    examples: List[ExampleOut]


class FormOut(BaseModel):
    form: str
    features: List[str] = []


class LemmaOut(BaseModel):
    id: int
    language: str
    lemma: str
    pos: str
    gender: Optional[str] = None
    frequency_per_million: Optional[float] = None
    status: str
    pronunciations: List[str]
    senses: List[SenseOut]
    forms: List[FormOut]
    forms_total: int
    source: Optional[SourceOut] = None


class FormHit(BaseModel):
    form: str
    length: int
    points: int
    has_definition: bool


class LemmaHit(BaseModel):
    id: int
    lemma: str
    pos: str
    definition: str


class SearchOut(BaseModel):
    query: str
    mode: str
    page: int
    page_size: int
    total: int                         # plafonné à MAX_PAGES × PAGE_SIZE
    forms: List[FormHit] = []
    lemmas: List[LemmaHit] = []


class AnagramHit(BaseModel):
    form: str
    length: int
    points: int                        # valeur des lettres posées, jokers à 0
    blanks: str = ""                   # lettres posées par les jokers


class AnagramsOut(BaseModel):
    letters: str
    jokers: int
    mode: str
    total: int
    results: List[AnagramHit]


class ListOut(BaseModel):
    type: str
    page: int
    page_size: int
    total: int
    forms: List[FormHit]


class MetaLanguage(BaseModel):
    language: str
    version: int
    published_at: Optional[str] = None
    game_forms: Optional[int] = None
    lemmas: Optional[int] = None
    senses: Optional[int] = None
    linked_pct: Optional[float] = None


class MetaSource(BaseModel):
    code: str
    name: str
    license: str
    license_url: Optional[str] = None
    version: str


class MetaOut(BaseModel):
    languages: List[MetaLanguage]
    sources: List[MetaSource]
    data_license: dict


# ── Outils ─────────────────────────────────────────────────────────────────

def _source(row) -> Optional[SourceOut]:
    if not row.get("source_name"):
        return None
    return SourceOut(name=row["source_name"], license=row["source_license"],
                     license_url=row["source_license_url"], url=row["source_url"])


def _features(value) -> List[str]:
    return [str(v) for v in value] if isinstance(value, list) else []


async def _summaries(session: AsyncSession, lang: str, lemma_rows) -> List[LemmaSummary]:
    ids = [r["id"] for r in lemma_rows]
    if not ids:
        return []
    defs: Dict[int, List[str]] = {i: [] for i in ids}
    for r in (await session.execute(text(
            "SELECT lemma_id, definition FROM ("
            "  SELECT lemma_id, definition, row_number() OVER (PARTITION BY lemma_id ORDER BY rank) AS n"
            "  FROM senses WHERE lemma_id = ANY(:ids) AND status = 'published') s "
            "WHERE n <= :k ORDER BY lemma_id, n"), {"ids": ids, "k": SUMMARY_SENSES})).mappings():
        defs[r["lemma_id"]].append(r["definition"])
    ipa: Dict[int, str] = {}
    for r in (await session.execute(text(
            "SELECT DISTINCT ON (lemma_id) lemma_id, ipa FROM pronunciations "
            "WHERE lemma_id = ANY(:ids) ORDER BY lemma_id, id"), {"ids": ids})).mappings():
        ipa[r["lemma_id"]] = r["ipa"]
    return [LemmaSummary(
        id=r["id"], lemma=r["lemma"], pos=r["pos"], gender=r["gender"],
        frequency_per_million=r["frequency_per_million"], ipa=ipa.get(r["id"]),
        definitions=defs[r["id"]], method=r.get("method"), features=_features(r.get("features")),
        source=_source(r)) for r in lemma_rows]


LEMMA_COLUMNS = """l.id, l.lemma, l.pos, l.gender, l.frequency_per_million, l.status, l.language,
    l.source_url, s.name AS source_name, s.license AS source_license, s.license_url AS source_license_url"""


def _pattern(q: str) -> str:
    """Motif de jeu → LIKE : ? = une lettre, * = plusieurs."""
    return q.replace("?", "_").replace("*", "%")


def _clean_query(q: str, allow_wildcards: bool) -> str:
    raw = (q or "").strip()
    if allow_wildcards:
        parts = re.split(r"([?*])", raw)
        keys = [p if p in ("?", "*") else (game_key(p) if p else "") for p in parts]
        if any(k is None for k in keys):
            raise HTTPException(422, "Lettres de A à Z, « ? » et « * » seulement.")
        return "".join(keys)
    key = game_key(raw)
    if key is None:
        raise HTTPException(422, "Lettres de A à Z seulement.")
    return key


async def _form_hits(session, where: str, params: dict, page: int, order: str = "form"):
    total = (await session.execute(text(
        f"SELECT count(*) FROM (SELECT 1 FROM game_forms g WHERE {where} LIMIT :cap) c"),
        {**params, "cap": MAX_PAGES * PAGE_SIZE})).scalar_one()
    rows = (await session.execute(text(
        f"SELECT g.form, g.length, g.points, "
        f"  EXISTS (SELECT 1 FROM inflections i WHERE i.game_form_id = g.id) AS has_definition "
        f"FROM game_forms g WHERE {where} ORDER BY {order} LIMIT :lim OFFSET :off"),
        {**params, "lim": PAGE_SIZE, "off": (page - 1) * PAGE_SIZE})).mappings()
    return total, [FormHit(**r) for r in rows]


# ── Routes ─────────────────────────────────────────────────────────────────

@router.get("/{lang}/words/{form}", response_model=WordOut, tags=["Mots"])
async def word(lang: Lang, form: str, response: Response, session: AsyncSession = Depends(get_session)):
    """Une forme : validité dans la liste du jeu, points, rallonges et lemmes reliés."""
    key = game_key(form)
    if key is None or len(key) > 32:
        raise HTTPException(422, "Lettres de A à Z seulement (accents acceptés).")
    g = (await session.execute(text(
        "SELECT id, form, length, points, front_hooks, back_hooks FROM game_forms "
        "WHERE language = :l AND form = :f AND in_game_list"), {"l": lang, "f": key})).mappings().first()
    if g:
        rows = (await session.execute(text(
            f"SELECT {LEMMA_COLUMNS}, i.method, i.features FROM inflections i "
            "JOIN lemmas l ON l.id = i.lemma_id LEFT JOIN sources s ON s.id = l.source_id "
            "WHERE i.game_form_id = :g "
            "ORDER BY l.frequency_per_million DESC NULLS LAST, l.lemma, l.pos"), {"g": g["id"]})).mappings().all()
    else:
        rows = (await session.execute(text(
            f"SELECT {LEMMA_COLUMNS} FROM lemmas l LEFT JOIN sources s ON s.id = l.source_id "
            "WHERE l.language = :l AND l.lemma_key = :k "
            "ORDER BY l.frequency_per_million DESC NULLS LAST, l.lemma, l.pos"), {"l": lang, "k": key})).mappings().all()
    response.headers["Cache-Control"] = CACHE
    return WordOut(
        form=key, language=lang, valid=bool(g), length=len(key),
        points=g["points"] if g else None,
        front_hooks=g["front_hooks"] if g else "", back_hooks=g["back_hooks"] if g else "",
        lemmas=await _summaries(session, lang, rows))


@router.get("/{lang}/lemmas/{lemma_id}", response_model=LemmaOut, tags=["Mots"])
async def lemma(lang: Lang, lemma_id: int, response: Response, session: AsyncSession = Depends(get_session)):
    """Fiche complète d'un lemme : sens, exemples, prononciation, formes jouables, source."""
    r = (await session.execute(text(
        f"SELECT {LEMMA_COLUMNS} FROM lemmas l LEFT JOIN sources s ON s.id = l.source_id "
        "WHERE l.id = :id AND l.language = :l"), {"id": lemma_id, "l": lang})).mappings().first()
    if not r:
        raise HTTPException(404, "Fiche introuvable.")
    senses = (await session.execute(text(
        "SELECT id, rank, definition, tags, topics, origin FROM senses "
        "WHERE lemma_id = :id AND status = 'published' ORDER BY rank"), {"id": lemma_id})).mappings().all()
    examples: Dict[int, List[ExampleOut]] = {s["id"]: [] for s in senses}
    if senses:
        for e in (await session.execute(text(
                "SELECT sense_id, text, reference FROM examples WHERE sense_id = ANY(:ids) "
                "ORDER BY sense_id, rank"), {"ids": list(examples)})).mappings():
            examples[e["sense_id"]].append(ExampleOut(text=e["text"], reference=e["reference"]))
    ipa = (await session.execute(text(
        "SELECT ipa FROM pronunciations WHERE lemma_id = :id ORDER BY id"), {"id": lemma_id})).scalars().all()
    forms_total = (await session.execute(text(
        "SELECT count(*) FROM inflections WHERE lemma_id = :id"), {"id": lemma_id})).scalar_one()
    forms = (await session.execute(text(
        "SELECT g.form, i.features FROM inflections i JOIN game_forms g ON g.id = i.game_form_id "
        "WHERE i.lemma_id = :id ORDER BY g.length, g.form LIMIT :lim"),
        {"id": lemma_id, "lim": MAX_LEMMA_FORMS})).mappings().all()
    response.headers["Cache-Control"] = CACHE
    return LemmaOut(
        id=r["id"], language=r["language"], lemma=r["lemma"], pos=r["pos"], gender=r["gender"],
        frequency_per_million=r["frequency_per_million"], status=r["status"], pronunciations=list(ipa),
        senses=[SenseOut(id=s["id"], rank=s["rank"], definition=s["definition"], tags=list(s["tags"] or []),
                         topics=list(s["topics"] or []), origin=s["origin"], examples=examples[s["id"]])
                for s in senses],
        forms=[FormOut(form=f["form"], features=_features(f["features"])) for f in forms],
        forms_total=forms_total, source=_source(r))


@router.get("/{lang}/search", response_model=SearchOut, tags=["Recherche"])
async def search(
    lang: Lang, response: Response,
    q: str = Query(..., min_length=1, max_length=60),
    mode: Literal["prefix", "suffix", "contains", "pattern", "definition"] = "prefix",
    length: Optional[int] = Query(None, ge=2, le=15),
    page: int = Query(1, ge=1, le=MAX_PAGES),
    session: AsyncSession = Depends(get_session),
):
    """Recherche par début, fin, contenu, motif (« ? » = une lettre, « * » = plusieurs)
    ou dans les définitions. 50 résultats par page, 20 pages au plus."""
    response.headers["Cache-Control"] = CACHE
    if mode == "definition":
        words = q.strip()
        if len(words) < 3:
            raise HTTPException(422, "Au moins 3 caractères pour chercher dans les définitions.")
        config = "french" if lang == "fr" else "english"
        where = (f"l.language = :l AND s.status = 'published' "
                 f"AND to_tsvector('{config}', s.definition) @@ websearch_to_tsquery('{config}', :q)")
        params = {"l": lang, "q": words}
        total = (await session.execute(text(
            f"SELECT count(*) FROM (SELECT DISTINCT l.id FROM senses s JOIN lemmas l ON l.id = s.lemma_id "
            f"WHERE {where} LIMIT :cap) c"), {**params, "cap": MAX_PAGES * PAGE_SIZE})).scalar_one()
        rows = (await session.execute(text(
            f"SELECT DISTINCT ON (l.frequency_per_million, l.id) l.id, l.lemma, l.pos, s.definition "
            f"FROM senses s JOIN lemmas l ON l.id = s.lemma_id WHERE {where} "
            f"ORDER BY l.frequency_per_million DESC NULLS LAST, l.id, s.rank LIMIT :lim OFFSET :off"),
            {**params, "lim": PAGE_SIZE, "off": (page - 1) * PAGE_SIZE})).mappings()
        return SearchOut(query=words, mode=mode, page=page, page_size=PAGE_SIZE, total=total,
                         lemmas=[LemmaHit(**r) for r in rows])

    key = _clean_query(q, allow_wildcards=(mode == "pattern"))
    if mode != "pattern" and len(key) < 2:
        raise HTTPException(422, "Au moins 2 lettres.")
    like = {"prefix": f"{key}%", "suffix": f"%{key}", "contains": f"%{key}%",
            "pattern": _pattern(key)}[mode]
    where = "g.language = :l AND g.in_game_list AND g.form LIKE :p"
    params = {"l": lang, "p": like}
    if length:
        where += " AND g.length = :n"
        params["n"] = length
    total, hits = await _form_hits(session, where, params, page, order="g.length, g.form")
    return SearchOut(query=key, mode=mode, page=page, page_size=PAGE_SIZE, total=total, forms=hits)


@router.get("/{lang}/anagrams", response_model=AnagramsOut, tags=["Recherche"])
async def anagrams(
    lang: Lang, response: Response,
    letters: str = Query(..., min_length=2, max_length=20, description="Tirage ; « ? » = joker"),
    mode: Literal["exact", "sub"] = Query("sub", description="exact : toutes les lettres ; sub : mots jouables avec une partie du tirage"),
    session: AsyncSession = Depends(get_session),
):
    """Mots jouables avec un tirage. Jusqu'à 2 jokers « ? »."""
    jokers = letters.count("?")
    key = game_key(letters.replace("?", "")) if letters.replace("?", "") else ""
    if key is None:
        raise HTTPException(422, "Lettres de A à Z et « ? » seulement.")
    if jokers > MAX_JOKERS:
        raise HTTPException(422, f"{MAX_JOKERS} jokers au plus.")
    limit = MAX_EXACT_LETTERS if mode == "exact" else MAX_SUB_LETTERS
    if len(key) + jokers > limit:
        raise HTTPException(422, f"{limit} lettres au plus.")
    await anagram_index.ensure(session, lang)
    found = anagram_index.find(lang, key, jokers, sub=(mode == "sub"))
    response.headers["Cache-Control"] = CACHE
    return AnagramsOut(letters=key + "?" * jokers, jokers=jokers, mode=mode, total=len(found),
                       results=[AnagramHit(form=f, length=len(f), points=p, blanks=b) for f, p, b in found[:500]])


LIST_TYPES = {
    "two-letters": ("g.length = 2", "g.form"),
    "three-letters": ("g.length = 3", "g.form"),
    "with-j": ("g.form LIKE '%J%'", "g.length, g.form"),
    "with-k": ("g.form LIKE '%K%'", "g.length, g.form"),
    "with-q": ("g.form LIKE '%Q%'", "g.length, g.form"),
    "with-w": ("g.form LIKE '%W%'", "g.length, g.form"),
    "with-x": ("g.form LIKE '%X%'", "g.length, g.form"),
    "with-y": ("g.form LIKE '%Y%'", "g.length, g.form"),
    "with-z": ("g.form LIKE '%Z%'", "g.length, g.form"),
    "q-without-u": ("g.form LIKE '%Q%' AND g.form NOT LIKE '%QU%'", "g.length, g.form"),
}


@router.get("/{lang}/lists/{list_type}", response_model=ListOut, tags=["Recherche"])
async def word_list(
    lang: Lang, list_type: str, response: Response,
    length: Optional[int] = Query(None, ge=2, le=15),
    page: int = Query(1, ge=1, le=MAX_PAGES),
    session: AsyncSession = Depends(get_session),
):
    """Listes utiles : mots de 2 et 3 lettres, mots avec J, K, Q, W, X, Y, Z, Q sans U."""
    if list_type not in LIST_TYPES:
        raise HTTPException(404, f"Listes disponibles : {', '.join(LIST_TYPES)}.")
    cond, order = LIST_TYPES[list_type]
    where = f"g.language = :l AND g.in_game_list AND {cond}"
    params = {"l": lang}
    if length:
        where += " AND g.length = :n"
        params["n"] = length
    total, hits = await _form_hits(session, where, params, page, order=order)
    response.headers["Cache-Control"] = CACHE
    return ListOut(type=list_type, page=page, page_size=PAGE_SIZE, total=total, forms=hits)


@router.get("/meta", response_model=MetaOut, tags=["Système"])
async def meta(response: Response, session: AsyncSession = Depends(get_session)):
    """Versions publiées, sources et licences (pour les mentions obligatoires)."""
    langs = (await session.execute(text(
        "SELECT DISTINCT ON (language) language, number, published_at, stats FROM dataset_versions "
        "WHERE status = 'published' ORDER BY language, number DESC"))).mappings().all()
    used_ids = set()
    for r in langs:
        ids = (r["stats"] or {}).get("source_ids") or {}
        used_ids.update(ids.values() if isinstance(ids, dict) else ids)
    srcs = (await session.execute(text(
        "SELECT id, code, name, license, license_url, version FROM sources ORDER BY code, id DESC"))).mappings().all()
    if used_ids:   # sources de la version publiée, plus la rédaction Verbatile (fiches relues)
        srcs = [s for s in srcs if s["id"] in used_ids or s["code"] == "verbatile-redaction"]
    response.headers["Cache-Control"] = "public, max-age=300"
    return MetaOut(
        languages=[MetaLanguage(
            language=r["language"], version=r["number"],
            published_at=r["published_at"].isoformat() if r["published_at"] else None,
            game_forms=(r["stats"] or {}).get("game_forms"), lemmas=(r["stats"] or {}).get("lemmas"),
            senses=(r["stats"] or {}).get("senses"), linked_pct=(r["stats"] or {}).get("linked_pct"))
            for r in langs],
        sources=[MetaSource(code=s["code"], name=s["name"], license=s["license"],
                            license_url=s["license_url"], version=s["version"]) for s in srcs],
        data_license=DATA_LICENSE)
