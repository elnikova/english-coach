"""Exercises built on *4000 Essential English Words*, Book 1.

The book groups its 600 words into 30 units of 20. Each unit's words are listed
here; everything shown to the learner — the clue, the sentence, the answer — is
read from her own cards, so an edited card changes the exercise with it.

Two drills per unit, both answered by typing:

  gap   the word is cut out of the sentence the book gives for it, and the
        unit's words are offered as a word bank, the way the book does it.
  clue  the book's own definition, with the word to be named. This is the
        book's crossword, without the grid.
"""

import json
import re

from coach import db, irregular

UNITS = []

BY_UNIT = {unit: terms for unit, terms in UNITS}
TERMS = {term: unit for unit, terms in UNITS for term in terms}


def _cards() -> dict:
    """Every book word that still has a card, by term. A word she keeps under a
    longer name ('the former') is found by its lookup key, which drops the
    article, so the unit is not left with a hole."""
    columns = ("SELECT id, term, term_key, translation, definition, examples, "
               "part_of_speech, learned FROM words WHERE ")
    marks = ",".join("?" * len(TERMS))
    found = {row["term"]: row for row in
             db.query(columns + "term IN (%s)" % marks, tuple(TERMS))}
    missing = [term for term in TERMS if term not in found]
    if missing:
        keys = {db.normalize_term(term): term for term in missing}
        rows = db.query(columns + "term_key IN (%s)" % ",".join("?" * len(keys)), tuple(keys))
        for row in rows:
            found.setdefault(keys[row["term_key"]], row)
    return found


# What a word picks up, by the stem it is added to. Kept apart on purpose: -er
# on a shortened stem would make 'love' swallow 'lover', which is its own word.
_WHOLE = ("", "s", "es", "d", "ed", "ing", "er", "est")
_DROPPED_E = ("ed", "ing")              # arrive -> arrived, arriving
_DROPPED_Y = ("ies", "ied", "ier", "iest")   # carry  -> carries, carried
_DOUBLED = ("ed", "ing", "er", "est")   # drop   -> dropped, dropping
_IRREGULAR = None


def _irregular() -> dict:
    """base -> its past and participle, from the irregular-verb list, so that
    'hung' is still recognised as 'hang'."""
    global _IRREGULAR
    if _IRREGULAR is None:
        _IRREGULAR = {verb[0]: (verb[1], verb[2]) for verb in irregular.all_verbs()}
    return _IRREGULAR


def _forms(term: str) -> list[str]:
    """The term as a sentence may spell it. Longest first, so that a regular
    expression prefers 'arriving' over 'arrive'."""
    low = term.lower()
    forms = {low + end for end in _WHOLE}
    if low.endswith("e"):
        forms.update(low[:-1] + end for end in _DROPPED_E)
    if low.endswith("y"):
        forms.update(low[:-1] + end for end in _DROPPED_Y)
    if re.fullmatch(r"[a-z]*[aeiou][bdgmnprt]", low):
        forms.update(low + low[-1] + end for end in _DOUBLED)
    for alternatives in _irregular().get(low, ()):
        forms.update(part.strip() for part in alternatives.split("/"))
    # a multi-word term keeps its own spelling only
    if " " in low:
        forms = {low}
    return sorted(forms, key=len, reverse=True)


def _pattern(term: str):
    return re.compile(r"\b(?:%s)\b" % "|".join(re.escape(f) for f in _forms(term)),
                      re.IGNORECASE)


def _blank(sentence: str, term: str) -> str | None:
    """Cut the word out of its sentence. None when it is not in there to cut:
    the sentence then carries no gap, so the item is skipped."""
    gap, count = _pattern(term).subn("____", sentence, count=1)
    return gap if count else None


def _mask(text: str, term: str) -> str:
    """Hide every mention of the word in its own definition, which would
    otherwise hand over the answer."""
    return _pattern(term).sub("____", text)


def unit(number: int) -> dict:
    """One unit: its two drills, with the answers, and what is missing."""
    terms = BY_UNIT.get(number)
    if not terms:
        raise KeyError(number)
    cards = _cards()
    bank = sorted((t for t in terms if t in cards), key=str.lower)
    gaps, clues, without = [], [], []
    for term in terms:
        card = cards.get(term)
        if card is None:
            without.append(term)
            continue
        examples = json.loads(card["examples"] or "[]")
        sentence = next((e["en"] for e in examples if e.get("en")), "")
        gap = _blank(sentence, term) if sentence else None
        if gap:
            gaps.append({"id": f"g{card['id']}", "word_id": card["id"], "answer": term,
                         "prompt": gap, "uk": card["translation"]})
        if card["definition"]:
            clues.append({"id": f"c{card['id']}", "word_id": card["id"], "answer": term,
                          "prompt": _mask(card["definition"], term),
                          "pos": card["part_of_speech"],
                          "uk": card["translation"]})
    return {"unit": number, "bank": bank, "gap": gaps, "clue": clues,
            "missing": without, "scores": scores(number)}


def listing() -> dict:
    """All 30 units with their size and best score, for the unit picker."""
    cards = _cards()
    best = {}
    for row in db.query("SELECT unit, kind, score, total FROM book_scores"):
        best[(row["unit"], row["kind"])] = (row["score"], row["total"])
    units = []
    for number, terms in UNITS:
        have = [t for t in terms if t in cards]
        learned = sum(1 for t in have if cards[t]["learned"])
        units.append({"unit": number, "words": len(terms), "have": len(have),
                      "learned": learned,
                      "gap": best.get((number, "gap")), "clue": best.get((number, "clue"))})
    return {"units": units, "words": len(TERMS), "have": len(cards)}


def scores(number: int) -> dict:
    return {row["kind"]: {"score": row["score"], "total": row["total"], "at": row["at"]}
            for row in db.query(
                "SELECT kind, score, total, at FROM book_scores WHERE unit = ?", (number,))}


def save_score(number: int, kind: str, score: int, total: int) -> dict:
    """Keep the best run of each drill, and when it was done."""
    if number not in BY_UNIT:
        raise KeyError(number)
    if kind not in ("gap", "clue"):
        raise ValueError(kind)
    db.execute(
        "INSERT INTO book_scores (unit, kind, score, total, at) "
        "VALUES (?, ?, ?, ?, datetime('now', 'localtime')) "
        "ON CONFLICT (unit, kind) DO UPDATE SET "
        "  score = CASE WHEN excluded.score > score THEN excluded.score ELSE score END, "
        "  total = excluded.total, "
        "  at = excluded.at",
        (number, kind, score, total))
    return scores(number)
