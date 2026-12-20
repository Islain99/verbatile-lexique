# pipeline/staging.py — chargement en brouillon (schéma « staging ») et publication.
#
# Le brouillon est écrit dans des tables à clés naturelles (langue, lemme,
# nature…), sans toucher aux tables publiques. La publication fusionne le
# brouillon dans les tables publiques, dans une seule transaction :
#   - les identifiants des formes, lemmes et sens restent stables (upsert) ;
#   - les lemmes « corrected » ou « written » (travail humain) ne sont jamais modifiés ;
#   - les sens d'origine ai_draft ou human ne sont jamais modifiés.
import json
from typing import Iterable, Sequence

import asyncpg

STAGING_DDL = """
CREATE SCHEMA IF NOT EXISTS staging;
CREATE TABLE IF NOT EXISTS staging.game_forms (
    language text, form text, length smallint, points smallint, alphagram text,
    front_hooks text, back_hooks text
);
CREATE TABLE IF NOT EXISTS staging.lemmas (
    language text, lemma text, pos text, lemma_key text, gender text,
    frequency_per_million double precision, source_url text
);
CREATE TABLE IF NOT EXISTS staging.inflections (
    language text, form text, lemma text, pos text, method text, features text  -- JSON
);
CREATE TABLE IF NOT EXISTS staging.senses (
    language text, lemma text, pos text, rank smallint, definition text,
    tags text[], topics text[]
);
CREATE TABLE IF NOT EXISTS staging.examples (
    language text, lemma text, pos text, sense_rank smallint, rank smallint,
    text text, reference text
);
CREATE TABLE IF NOT EXISTS staging.pronunciations (
    language text, lemma text, pos text, ipa text, variant text
);
"""

# Index créés après le COPY (plus rapide), indispensables aux jointures de la publication
STAGING_INDEXES = """
CREATE INDEX IF NOT EXISTS stg_game_forms_key ON staging.game_forms (language, form);
CREATE INDEX IF NOT EXISTS stg_lemmas_key ON staging.lemmas (language, lemma, pos);
CREATE INDEX IF NOT EXISTS stg_inflections_key ON staging.inflections (language, form);
CREATE INDEX IF NOT EXISTS stg_senses_key ON staging.senses (language, lemma, pos, rank);
CREATE INDEX IF NOT EXISTS stg_examples_key ON staging.examples (language, lemma, pos, sense_rank);
CREATE INDEX IF NOT EXISTS stg_pronunciations_key ON staging.pronunciations (language, lemma, pos);
"""

STAGING_TABLES = ("game_forms", "lemmas", "inflections", "senses", "examples", "pronunciations")


async def reset_staging(conn: asyncpg.Connection, language: str) -> None:
    await conn.execute(STAGING_DDL)
    for t in STAGING_TABLES:
        await conn.execute(f"DELETE FROM staging.{t} WHERE language = $1", language)


async def index_staging(conn: asyncpg.Connection) -> None:
    await conn.execute(STAGING_INDEXES)
    for t in STAGING_TABLES:
        await conn.execute(f"ANALYZE staging.{t}")


async def copy_rows(conn: asyncpg.Connection, table: str, columns: Sequence[str],
                    rows: Iterable[tuple]) -> int:
    records = list(rows)
    if records:
        await conn.copy_records_to_table(table, schema_name="staging", columns=list(columns),
                                         records=records)
    return len(records)


def jsonb(value) -> str:
    return json.dumps(value, ensure_ascii=False)


async def register_source(conn: asyncpg.Connection, code: str, name: str, license: str,
                          license_url: str, version: str, url: str, sha256: str) -> int:
    return await conn.fetchval(
        """
        INSERT INTO sources (code, name, license, license_url, version, url, sha256)
        VALUES ($1, $2, $3, $4, $5, $6, $7)
        ON CONFLICT (code, version) DO UPDATE SET sha256 = EXCLUDED.sha256, url = EXCLUDED.url
        RETURNING id
        """,
        code, name, license, license_url, version, url, sha256,
    )


async def regression_ratio(conn: asyncpg.Connection, language: str) -> tuple[int, int]:
    """(lemmes importés publiés absents du brouillon, lemmes importés publiés)."""
    published = await conn.fetchval(
        "SELECT count(*) FROM lemmas WHERE language = $1 AND status IN ('imported', 'reviewed')", language)
    missing = await conn.fetchval(
        """
        SELECT count(*) FROM lemmas l
        WHERE l.language = $1 AND l.status IN ('imported', 'reviewed')
          AND NOT EXISTS (SELECT 1 FROM staging.lemmas s
                          WHERE s.language = l.language AND s.lemma = l.lemma AND s.pos = l.pos)
        """, language)
    return missing, published


async def human_work_fingerprint(conn: asyncpg.Connection, language: str) -> str:
    """Empreinte du travail humain : doit être identique avant et après publication."""
    return await conn.fetchval(
        """
        SELECT md5(coalesce(string_agg(x, '|' ORDER BY x), '')) FROM (
            SELECT l.id || ':' || l.lemma || ':' || l.status AS x FROM lemmas l
             WHERE l.language = $1 AND l.status IN ('corrected', 'written')
            UNION ALL
            SELECT s.id || ':' || md5(s.definition) || ':' || s.origin || ':' || s.status FROM senses s
              JOIN lemmas l ON l.id = s.lemma_id
             WHERE l.language = $1 AND (l.status IN ('corrected', 'written') OR s.origin <> 'import')
        ) t
        """, language)


async def publish(conn: asyncpg.Connection, language: str, wiki_source_id: int,
                  lexique_source_id: int | None) -> dict:
    """Fusionne le brouillon dans les tables publiques. À appeler dans une transaction."""
    stats = {}
    # 1. Formes jouables : upsert ; celles qui ont quitté la liste restent, marquées hors liste
    stats["game_forms"] = await conn.fetchval(
        """
        WITH up AS (
          INSERT INTO game_forms (language, form, length, points, alphagram, in_game_list, front_hooks, back_hooks)
          SELECT language, form, length, points, alphagram, true, front_hooks, back_hooks
            FROM staging.game_forms WHERE language = $1
          ON CONFLICT (language, form) DO UPDATE SET
            length = EXCLUDED.length, points = EXCLUDED.points, alphagram = EXCLUDED.alphagram,
            in_game_list = true, front_hooks = EXCLUDED.front_hooks, back_hooks = EXCLUDED.back_hooks
          RETURNING 1)
        SELECT count(*) FROM up
        """, language)
    await conn.execute(
        """
        UPDATE game_forms g SET in_game_list = false
         WHERE g.language = $1 AND g.in_game_list
           AND NOT EXISTS (SELECT 1 FROM staging.game_forms s WHERE s.language = g.language AND s.form = g.form)
        """, language)

    # 2. Lemmes : upsert, sauf travail humain
    await conn.execute(
        """
        INSERT INTO lemmas (language, lemma, pos, lemma_key, gender, frequency_per_million,
                            status, source_id, source_url)
        SELECT language, lemma, pos, lemma_key, gender, frequency_per_million, 'imported', $2, source_url
          FROM staging.lemmas WHERE language = $1
        ON CONFLICT (language, lemma, pos) DO UPDATE SET
          lemma_key = EXCLUDED.lemma_key, gender = EXCLUDED.gender,
          frequency_per_million = EXCLUDED.frequency_per_million,
          source_id = EXCLUDED.source_id, source_url = EXCLUDED.source_url, updated_at = now()
        WHERE lemmas.status IN ('imported', 'reviewed')
        """, language, wiki_source_id)
    # Lemmes importés disparus de la source : retirés (le contrôle de régression borne leur nombre)
    stats["lemmas_removed"] = int((await conn.execute(
        """
        DELETE FROM lemmas l
         WHERE l.language = $1 AND l.status IN ('imported', 'reviewed')
           AND NOT EXISTS (SELECT 1 FROM staging.lemmas s
                            WHERE s.language = l.language AND s.lemma = l.lemma AND s.pos = l.pos)
           AND NOT EXISTS (SELECT 1 FROM senses x WHERE x.lemma_id = l.id AND x.origin <> 'import')
        """, language)).split()[-1])

    # Lemmes que l'import a le droit de réécrire
    await conn.execute("DROP TABLE IF EXISTS pg_temp.touch")
    await conn.execute(
        """
        CREATE TEMP TABLE touch ON COMMIT DROP AS
        SELECT l.id, l.lemma, l.pos FROM lemmas l
         WHERE l.language = $1 AND l.status IN ('imported', 'reviewed')
        """, language)
    await conn.execute("CREATE INDEX ON touch (lemma, pos)")

    # 3. Liens forme → lemme (hors liens ajoutés à la main)
    await conn.execute(
        """
        DELETE FROM inflections i USING game_forms g
         WHERE i.game_form_id = g.id AND g.language = $1 AND i.method <> 'manual'
        """, language)
    stats["inflections"] = int((await conn.execute(
        """
        INSERT INTO inflections (game_form_id, lemma_id, method, features, source_id)
        SELECT g.id, l.id, s.method, s.features::jsonb,
               CASE WHEN s.method = 'lexique' THEN $3::int ELSE $2::int END
          FROM staging.inflections s
          JOIN game_forms g ON g.language = s.language AND g.form = s.form
          JOIN lemmas l ON l.language = s.language AND l.lemma = s.lemma AND l.pos = s.pos
         WHERE s.language = $1
        ON CONFLICT (game_form_id, lemma_id) DO NOTHING
        """, language, wiki_source_id, lexique_source_id)).split()[-1])

    # 4. Sens : upsert par (lemme, rang) pour garder les identifiants ; jamais sur le travail humain
    stats["senses"] = int((await conn.execute(
        """
        INSERT INTO senses (lemma_id, rank, definition, tags, topics, origin, status, source_id)
        SELECT t.id, s.rank, s.definition, s.tags, s.topics, 'import', 'published', $2
          FROM staging.senses s JOIN touch t ON t.lemma = s.lemma AND t.pos = s.pos
         WHERE s.language = $1
        ON CONFLICT (lemma_id, rank) DO UPDATE SET
          definition = EXCLUDED.definition, tags = EXCLUDED.tags, topics = EXCLUDED.topics,
          source_id = EXCLUDED.source_id
        WHERE senses.origin = 'import'
        """, language, wiki_source_id)).split()[-1])
    await conn.execute(
        """
        DELETE FROM senses x USING touch t
         WHERE x.lemma_id = t.id AND x.origin = 'import'
           AND NOT EXISTS (SELECT 1 FROM staging.senses s
                            WHERE s.language = $1 AND s.lemma = t.lemma AND s.pos = t.pos AND s.rank = x.rank)
        """, language)

    # 5. Exemples des sens importés : remplacés
    await conn.execute(
        """
        DELETE FROM examples e USING senses x, touch t
         WHERE e.sense_id = x.id AND x.lemma_id = t.id AND x.origin = 'import'
        """)
    stats["examples"] = int((await conn.execute(
        """
        INSERT INTO examples (sense_id, rank, text, reference, source_id)
        SELECT x.id, e.rank, e.text, e.reference, $2
          FROM staging.examples e
          JOIN touch t ON t.lemma = e.lemma AND t.pos = e.pos
          JOIN senses x ON x.lemma_id = t.id AND x.rank = e.sense_rank AND x.origin = 'import'
         WHERE e.language = $1
        """, language, wiki_source_id)).split()[-1])

    # 6. Prononciations : remplacées
    await conn.execute("DELETE FROM pronunciations p USING touch t WHERE p.lemma_id = t.id")
    stats["pronunciations"] = int((await conn.execute(
        """
        INSERT INTO pronunciations (lemma_id, ipa, variant, source_id)
        SELECT t.id, p.ipa, p.variant, $2
          FROM staging.pronunciations p JOIN touch t ON t.lemma = p.lemma AND t.pos = p.pos
         WHERE p.language = $1
        ON CONFLICT (lemma_id, ipa) DO NOTHING
        """, language, wiki_source_id)).split()[-1])
    return stats
