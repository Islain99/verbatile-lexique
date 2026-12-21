# pipeline/frequency_en.py — fréquences anglaises tirées de wordfreq.
#
# wordfreq (Robyn Speer) : données sous CC BY-SA 4.0, figées depuis 2021 ; elles
# servent à classer les homographes et les orphelines, pas à mesurer l'usage récent.
# Même interface que Lexique pour run_import : forms, form_freq, frequency().
from typing import Dict, Iterable, Optional, Set

WORDFREQ_META = ("wordfreq-en", "wordfreq (Robyn Speer)", "CC BY-SA 4.0",
                 "https://creativecommons.org/licenses/by-sa/4.0/",
                 "https://github.com/rspeer/wordfreq")


class WordFreq:
    def __init__(self, lang: str = "en") -> None:
        try:
            from wordfreq import word_frequency
        except ImportError as exc:                       # pragma: no cover
            raise SystemExit("wordfreq manquant : pip install -r requirements-dev.txt") from exc
        import wordfreq
        self._freq = word_frequency
        self.lang = lang
        self.version = getattr(wordfreq, "__version__", "") or _installed_version()
        self.forms: Dict[str, Set[str]] = {}            # pas de table forme → lemme
        self.form_freq: Dict[str, float] = {}

    def index_forms(self, forms: Iterable[str]) -> None:
        """Fréquence de chaque forme du jeu (pour trier les orphelines)."""
        for f in forms:
            v = self._freq(f.lower(), self.lang)
            if v:
                self.form_freq[f] = round(v * 1e6, 3)

    def frequency(self, lemma: str, pos: str) -> Optional[float]:
        """Fréquence par million de mots ; None si le mot est inconnu de wordfreq."""
        v = self._freq(lemma.lower(), self.lang)
        return round(v * 1e6, 3) if v else None


def _installed_version() -> str:
    try:
        from importlib.metadata import version
        return version("wordfreq")
    except Exception:                                    # pragma: no cover
        return "inconnue"
