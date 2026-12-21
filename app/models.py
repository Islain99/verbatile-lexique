# app/models.py — schéma de la base lexicale (phase 3).
#
# Trois niveaux :
#   game_forms  : forme jouable, graphie de jeu (ELEVE, MANGEAIENT)
#   lemmas      : entrée de dictionnaire (élève, nom ; élevé, adjectif ; élever, verbe)
#   senses      : chaque définition d'un lemme
# inflections relie une forme jouable à ses lemmes (une forme peut en avoir plusieurs).
#
# Provenance : toute ligne de contenu porte un source_id. Une correction humaine
# passe le lemme au statut « corrected » : un nouvel import ne le touche plus.
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index,
    Integer, SmallInteger, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

LANGUAGE = String(2)          # fr, en


class Source(Base):
    """Un fichier source importé (Wiktionnaire, Lexique…) dans une version donnée."""
    __tablename__ = "sources"
    __table_args__ = (UniqueConstraint("code", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(40))             # wiktionnaire-fr, lexique-4
    name: Mapped[str] = mapped_column(String(120))
    license: Mapped[str] = mapped_column(String(60))           # CC BY-SA 4.0
    license_url: Mapped[Optional[str]] = mapped_column(Text)
    version: Mapped[str] = mapped_column(String(60))           # date de l'export ou numéro
    url: Mapped[Optional[str]] = mapped_column(Text)           # adresse de téléchargement
    sha256: Mapped[Optional[str]] = mapped_column(String(64))
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DatasetVersion(Base):
    """Une exécution du pipeline pour une langue : brouillon, puis publiée."""
    __tablename__ = "dataset_versions"
    __table_args__ = (
        UniqueConstraint("language", "number"),
        CheckConstraint("status IN ('draft', 'published', 'archived', 'rejected')", name="ck_version_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    language: Mapped[str] = mapped_column(LANGUAGE)
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="draft")
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)          # chiffres du rapport
    checks: Mapped[dict] = mapped_column(JSONB, default=dict)         # contrôles et résultat
    game_list_sha256: Mapped[Optional[str]] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    notes: Mapped[Optional[str]] = mapped_column(Text)


class GameForm(Base):
    """Forme jouable de la liste du jeu (ODS, ENABLE)."""
    __tablename__ = "game_forms"
    __table_args__ = (
        UniqueConstraint("language", "form"),
        Index("ix_game_forms_lang_length", "language", "length"),
        Index("ix_game_forms_lang_alphagram", "language", "alphagram"),
        Index("ix_game_forms_form_trgm", "form", postgresql_using="gin",
              postgresql_ops={"form": "gin_trgm_ops"}),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    language: Mapped[str] = mapped_column(LANGUAGE)
    form: Mapped[str] = mapped_column(String(32))                # ELEVE
    length: Mapped[int] = mapped_column(SmallInteger)
    points: Mapped[int] = mapped_column(SmallInteger)            # valeur des pièces, sans cases bonus
    alphagram: Mapped[str] = mapped_column(String(32))           # lettres triées : CEHIN
    in_game_list: Mapped[bool] = mapped_column(Boolean, default=True)
    front_hooks: Mapped[str] = mapped_column(String(26), default="")   # lettres qu'on peut mettre devant
    back_hooks: Mapped[str] = mapped_column(String(26), default="")    # lettres qu'on peut mettre derrière


class Lemma(Base):
    """Entrée de dictionnaire : un mot avec sa nature."""
    __tablename__ = "lemmas"
    __table_args__ = (
        UniqueConstraint("language", "lemma", "pos"),
        Index("ix_lemmas_key_trgm", "lemma_key", postgresql_using="gin",
              postgresql_ops={"lemma_key": "gin_trgm_ops"}),
        CheckConstraint("status IN ('imported', 'reviewed', 'corrected', 'written')", name="ck_lemma_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    language: Mapped[str] = mapped_column(LANGUAGE)
    lemma: Mapped[str] = mapped_column(String(64))               # élève
    lemma_key: Mapped[str] = mapped_column(String(64), index=True)   # ELEVE
    pos: Mapped[str] = mapped_column(String(24))                 # noun, verb, adj…
    gender: Mapped[Optional[str]] = mapped_column(String(20))    # masculine, feminine, masculine-feminine
    frequency_per_million: Mapped[Optional[float]] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(10), default="imported")
    source_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sources.id"))
    source_url: Mapped[Optional[str]] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class Inflection(Base):
    """Lien forme jouable → lemme, avec les traits de la flexion."""
    __tablename__ = "inflections"
    __table_args__ = (
        UniqueConstraint("game_form_id", "lemma_id"),
        Index("ix_inflections_lemma", "lemma_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    game_form_id: Mapped[int] = mapped_column(ForeignKey("game_forms.id", ondelete="CASCADE"))
    lemma_id: Mapped[int] = mapped_column(ForeignKey("lemmas.id", ondelete="CASCADE"))
    # direct | form_of | forms | glose | lexique | manual
    method: Mapped[str] = mapped_column(String(12))
    features: Mapped[Optional[list]] = mapped_column(JSONB)      # ["plural"], ["imperfect", "third-person"]
    source_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sources.id"))


class Sense(Base):
    """Une définition d'un lemme."""
    __tablename__ = "senses"
    __table_args__ = (
        UniqueConstraint("lemma_id", "rank"),
        CheckConstraint("origin IN ('import', 'ai_draft', 'human')", name="ck_sense_origin"),
        CheckConstraint("status IN ('published', 'pending_review', 'rejected')", name="ck_sense_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    lemma_id: Mapped[int] = mapped_column(ForeignKey("lemmas.id", ondelete="CASCADE"))
    rank: Mapped[int] = mapped_column(SmallInteger)
    definition: Mapped[str] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)      # registre : familier, vieilli…
    topics: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)    # domaine : cuisine, droit…
    # Origine : import (source libre), ai_draft (brouillon IA), human (rédaction)
    origin: Mapped[str] = mapped_column(String(10), default="import")
    # Un brouillon IA reste « pending_review » tant qu'un humain ne l'a pas relu ;
    # l'API publique ne sert que les sens « published ».
    status: Mapped[str] = mapped_column(String(16), default="published")
    source_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sources.id"))
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(120))
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class Example(Base):
    """Phrase d'exemple d'un sens."""
    __tablename__ = "examples"
    __table_args__ = (UniqueConstraint("sense_id", "rank"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    sense_id: Mapped[int] = mapped_column(ForeignKey("senses.id", ondelete="CASCADE"))
    rank: Mapped[int] = mapped_column(SmallInteger)
    text: Mapped[str] = mapped_column(Text)
    reference: Mapped[Optional[str]] = mapped_column(Text)       # auteur, œuvre, date
    source_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sources.id"))


class Pronunciation(Base):
    """Transcription en alphabet phonétique international."""
    __tablename__ = "pronunciations"
    __table_args__ = (UniqueConstraint("lemma_id", "ipa"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    lemma_id: Mapped[int] = mapped_column(ForeignKey("lemmas.id", ondelete="CASCADE"))
    ipa: Mapped[str] = mapped_column(String(80))
    variant: Mapped[Optional[str]] = mapped_column(String(80))   # région, prononciation alternative
    source_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sources.id"))


class EditorialChange(Base):
    """Journal de toute modification humaine (ou brouillon IA) d'une fiche."""
    __tablename__ = "editorial_changes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    table_name: Mapped[str] = mapped_column(String(40))
    row_id: Mapped[int] = mapped_column(BigInteger)
    before: Mapped[Optional[dict]] = mapped_column(JSONB)
    after: Mapped[Optional[dict]] = mapped_column(JSONB)
    author: Mapped[str] = mapped_column(String(120))
    reason: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DefinitionDraft(Base):
    """Brouillon de fiche rédigé par IA pour une forme orpheline, en attente de relecture."""
    __tablename__ = "definition_drafts"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'failed')", name="ck_draft_status"),
        Index("ix_drafts_lang_status", "language", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    language: Mapped[str] = mapped_column(LANGUAGE)
    form: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(10), default="pending")
    proposal: Mapped[dict] = mapped_column(JSONB)
    model: Mapped[Optional[str]] = mapped_column(String(60))
    usage: Mapped[Optional[dict]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(120))
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[Optional[str]] = mapped_column(Text)
    lemma_id: Mapped[Optional[int]] = mapped_column(ForeignKey("lemmas.id", ondelete="SET NULL"))
