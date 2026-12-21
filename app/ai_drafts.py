# app/ai_drafts.py — brouillons de fiches par IA pour les formes orphelines (phase 7).
#
# Une forme orpheline est jouable (liste du jeu) mais aucune source libre ne
# la relie à un lemme. Claude propose une fiche courte ; elle n'est JAMAIS
# publiée telle quelle : un humain la relit dans le tableau de bord admin.
#
# Réglages (variables Railway) :
#   ANTHROPIC_API_KEY   clé de l'API Claude (lue directement par le SDK)
#   LEXICON_AI_MODEL    modèle, claude-opus-5-5 par défaut
#   LEXICON_AI_EFFORT   effort de réflexion : low, medium (défaut), high
# Repli côté serveur activé (fallbacks="default") : si le modèle décline une
# demande, l'API la relance sur un autre modèle dans le même appel.
import logging
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from app.config import get_settings

logger = logging.getLogger("lexique.ai")

FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_DEFINITIONS = 3

POS = Literal["noun", "verb", "adj", "adv", "pron", "prep", "conj", "intj", "det", "num",
              "article", "particle", "onomatopoeia", "contraction"]


class DraftProposal(BaseModel):
    """Fiche proposée par l'IA (format imposé par la sortie structurée)."""
    lemma: str = Field(description="Forme de dictionnaire, en minuscules, avec accents (ex. enfoncer).")
    pos: POS
    gender: Optional[Literal["masculine", "feminine", "masculine-feminine"]] = None
    features: List[str] = Field(default_factory=list,
                                description="Traits de la forme jouée si c'est une flexion (plural, feminine, "
                                            "past-participle, third-person…). Vide si c'est le lemme lui-même.")
    definitions: List[str] = Field(description="1 à 3 définitions courtes, style dictionnaire.")
    confidence: Literal["high", "medium", "low"]
    notes: str = Field(default="", description="Doute, sens rare, régionalisme : ce que le relecteur doit vérifier.")


LANG_NAME = {"fr": "français", "en": "anglais"}

SYSTEM = """Tu rédiges des fiches de dictionnaire pour Verbatile, un jeu de lettres en français et en anglais.
On te donne une forme tirée de la liste officielle du jeu : elle est valide au jeu, mais aucune source libre
ne l'explique. Ta fiche sera relue par un humain avant d'être publiée.

Règles :
- Identifie le lemme (forme de dictionnaire) et sa nature. Si la forme est une flexion (pluriel, féminin,
  conjugaison), donne le lemme et les traits de la flexion dans « features ».
- Définitions : 1 à 3, les sens les plus courants d'abord, 200 caractères au plus chacune, dans la langue du mot,
  au style neutre d'un dictionnaire, sans exemple ni étymologie. Ne recopie pas un dictionnaire protégé :
  reformule avec tes propres mots.
- Le genre ne concerne que les noms (et les adjectifs variables en français) ; laisse-le vide sinon.
- Si tu ne connais pas le mot ou hésites entre plusieurs lectures, dis-le : « confidence » à low et explique
  dans « notes ». N'invente jamais un sens."""


def _prompt(lang: str, form: str, hints: List[str]) -> str:
    lines = [f"Langue : {LANG_NAME.get(lang, lang)}", f"Forme jouée (graphie du jeu, sans accents) : {form}"]
    if hints:
        lines.append("Lemmes proches déjà présents dans la base (pour t'aider, pas forcément liés) : "
                     + ", ".join(hints))
    return "\n".join(lines)


class DraftError(Exception):
    """L'IA n'a pas produit de fiche exploitable (refus, sortie tronquée, clé absente)."""


_client = None


def get_client():
    """Client asynchrone partagé ; remplacé par un faux client dans les tests."""
    global _client
    if _client is None:
        from anthropic import AsyncAnthropic
        _client = AsyncAnthropic(max_retries=3)
    return _client


def set_client(client) -> None:
    global _client
    _client = client


async def draft_for(lang: str, form: str, hints: List[str]) -> tuple[DraftProposal, str, dict]:
    """Demande une fiche à Claude. Renvoie (proposition, modèle, jetons)."""
    settings = get_settings()
    response = await get_client().beta.messages.parse(
        model=settings.LEXICON_AI_MODEL,
        max_tokens=4000,
        betas=[FALLBACK_BETA],
        fallbacks="default",
        output_config={"effort": settings.LEXICON_AI_EFFORT},
        system=SYSTEM,
        messages=[{"role": "user", "content": _prompt(lang, form, hints)}],
        output_format=DraftProposal,
    )
    if response.stop_reason == "refusal":
        raise DraftError("Le modèle a décliné la demande.")
    if response.stop_reason == "max_tokens":
        raise DraftError("Réponse tronquée.")
    proposal = response.parsed_output
    if proposal is None:
        raise DraftError("Réponse illisible.")
    proposal.definitions = [d.strip() for d in proposal.definitions if d and d.strip()][:MAX_DEFINITIONS]
    if not proposal.definitions:
        raise DraftError("Aucune définition proposée.")
    usage = getattr(response, "usage", None)
    tokens = {"input": getattr(usage, "input_tokens", None), "output": getattr(usage, "output_tokens", None)}
    return proposal, getattr(response, "model", settings.LEXICON_AI_MODEL), tokens
