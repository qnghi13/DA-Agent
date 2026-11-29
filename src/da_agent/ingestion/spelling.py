"""Spellings of one value in a text column, merged by code without a dictionary (ADR 0056).

Values are compared only with other values of the same column. Two spellings are one value when
they differ in case, spaces, or where a word's tone mark sits ("hoà", "hòa"); and a spelling
typed with no accents at all joins the accented spelling it matches, when exactly one does.
Near spellings that differ in letters ("Thép D10", "Thép D12") are different values: most such
pairs in real shops are different products or people, so code never merges them.
"""

import unicodedata
from collections import defaultdict
from collections.abc import Mapping

from pydantic import BaseModel, Field

# Vietnamese tone marks as combining characters: grave, acute, tilde, hook above, dot below.
# The other marks (circumflex, breve, horn) change the vowel and stay in the key.
TONE_MARKS = frozenset("̣̀́̃̉")


class SpellingMerge(BaseModel):
    canonical: str = Field(description="The spelling every variant was rewritten to.")
    variants: list[str] = Field(description="Other spellings of the same value.")
    rows: int = Field(description="Cells rewritten to the canonical spelling.")


def _word_key(word: str) -> str:
    decomposed = unicodedata.normalize("NFD", word)
    tones = sorted(ch for ch in decomposed if ch in TONE_MARKS)
    base = "".join(ch for ch in decomposed if ch not in TONE_MARKS)
    return unicodedata.normalize("NFC", base) + "".join(tones)


def tidy(value: str) -> str:
    """One space between words and none around them; non-breaking spaces count as spaces."""
    return " ".join(value.split())


def exact_key(value: str) -> str:
    """The same for spellings that differ only in case, spaces, or tone placement."""
    return "".join(_word_key(word) for word in value.lower().split())


def loose_key(value: str) -> str:
    """exact_key without any accent, so a name typed without accents matches its spelling."""
    decomposed = unicodedata.normalize("NFD", value.lower().replace("đ", "d"))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch) and not ch.isspace())


def has_accents(value: str) -> bool:
    lowered = value.lower()
    return "đ" in lowered or any(
        unicodedata.combining(ch) for ch in unicodedata.normalize("NFD", lowered)
    )


def _most_frequent(spellings: Mapping[str, int]) -> str:
    """Most cells first, then the smallest string, so ties resolve the same way every time."""
    return min(spellings, key=lambda spelling: (-spellings[spelling], spelling))


def merge_spellings(counts: Mapping[str, int]) -> list[SpellingMerge]:
    """Groups of spellings that are one value, from each spelling's cell count. The canonical
    spelling is the most frequent one, tidied, so a padded value is trimmed even when it has no
    other spelling. Blank cells are not spellings. Largest groups first."""
    classes: dict[str, dict[str, int]] = defaultdict(dict)
    for spelling, count in counts.items():
        if spelling.strip():
            classes[exact_key(spelling)][spelling] = count
    by_loose: dict[str, list[str]] = defaultdict(list)
    for key in classes:
        by_loose[loose_key(key)].append(key)

    groups: list[tuple[str, dict[str, int]]] = []
    for keys in by_loose.values():
        accented = [k for k in keys if has_accents(k)]
        if len(accented) == 1 and len(keys) > 1:
            merged = {s: n for k in keys for s, n in classes[k].items()}
            groups.append((_most_frequent(classes[accented[0]]), merged))
        else:
            groups.extend((_most_frequent(classes[k]), classes[k]) for k in keys)

    merges: list[SpellingMerge] = []
    for best, spellings in groups:
        canonical = tidy(best)
        variants = sorted(s for s in spellings if s != canonical)
        if variants:
            rows = sum(spellings[s] for s in variants)
            merges.append(SpellingMerge(canonical=canonical, variants=variants, rows=rows))
    return sorted(merges, key=lambda m: (-m.rows, m.canonical))
