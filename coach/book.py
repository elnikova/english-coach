"""Exercises built on *4000 Essential English Words*, Book 1.

The book groups its 600 words into 30 units of 20. The table book_words says
which word is in which unit; everything shown to the learner — the clue, the
sentence, the answer — is read from her own cards, so an edited card changes
the exercise with it. The words and the exercises get there through seed.py.

The units are kept only to name an answer and to say where an exercise
comes from; she practises one kind of exercise at a time, across the whole
book, a sheet of twenty at a go. Two kinds are built from her cards:

  gap   the word is cut out of the sentence the book gives for it, and the
        unit's words are offered as a word bank, the way the book does it.
  clue  the book's own definition, with the word to be named. This is the
        book's crossword, without the grid.
"""

import functools
import json
import random
import re

from coach import db, irregular


def _terms() -> dict:
    """Every word of the book, with the unit it is in."""
    return {row["term"]: row["unit"] for row in
            db.query("SELECT term, unit FROM book_words ORDER BY unit, id")}


def _cards(terms: dict) -> dict:
    """Every book word that still has a card, by term. A word she keeps under a
    longer name ('the former') is found by its lookup key, which drops the
    article, so the unit is not left with a hole."""
    columns = ("SELECT id, term, term_key, translation, definition, examples, "
               "transcription, part_of_speech, learned FROM words WHERE ")
    marks = ",".join("?" * len(terms))
    found = {row["term"]: row for row in
             db.query(columns + "term IN (%s)" % marks, tuple(terms))}
    missing = [term for term in terms if term not in found]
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


def _forms(term: str, verbs: dict) -> list[str]:
    """The term as a sentence may spell it. verbs is irregular.forms(), so that
    'hung' is still recognised as 'hang'. Longest first, so that a regular
    expression prefers 'arriving' over 'arrive'."""
    low = term.lower()
    forms = {low + end for end in _WHOLE}
    if low.endswith("e"):
        forms.update(low[:-1] + end for end in _DROPPED_E)
    if low.endswith("y"):
        forms.update(low[:-1] + end for end in _DROPPED_Y)
    if re.fullmatch(r"[a-z]*[aeiou][bdgmnprt]", low):
        forms.update(low + low[-1] + end for end in _DOUBLED)
    for alternatives in verbs.get(low, ()):
        forms.update(part.strip() for part in alternatives.split("/"))
    # a multi-word term keeps its own spelling only
    if " " in low:
        forms = {low}
    return sorted(forms, key=len, reverse=True)


@functools.lru_cache(maxsize=4096)
def _compiled(forms: tuple):
    return re.compile(r"\b(?:%s)\b" % "|".join(re.escape(f) for f in forms), re.IGNORECASE)


def _pattern(term: str, verbs: dict):
    # Kept between requests: there are more book words than re's own cache holds
    return _compiled(tuple(_forms(term, verbs)))


def _blank(sentence: str, term: str, verbs: dict) -> str | None:
    """Cut the word out of its sentence. None when it is not in there to cut:
    the sentence then carries no gap, so the item is skipped."""
    gap, count = _pattern(term, verbs).subn("____", sentence, count=1)
    return gap if count else None


def _mask(text: str, term: str, verbs: dict) -> str:
    """Hide every mention of the word in its own definition, which would
    otherwise hand over the answer."""
    return _pattern(term, verbs).sub("____", text)


KINDS = ("gap", "clue", "choose", "pick2", "puzzle", "domake")
GENERATED = ("gap", "clue")        # built from the cards every time they are asked for
STORED = ("choose", "pick2", "puzzle", "domake")   # written down, not derived from a card

# Everything here is held in one table, and a row says which unit of the book
# it came from. The do/make pairs come from no unit, so they are filed under 0.
NO_UNIT = 0


def _answers() -> dict:
    """Everything she has answered, by item id."""
    return {row["item"]: {"typed": row["typed"], "state": row["state"], "at": row["at"]}
            for row in db.query("SELECT item, typed, state, at FROM book_answers")}


def _sources() -> tuple:
    """What the drills are built from: the words, their cards, the verb forms."""
    terms = _terms()
    return terms, _cards(terms), irregular.forms()


def _generated(kind: str, sources: tuple | None = None) -> list[dict]:
    """The drills built from her cards, for every book word that has one. A
    word with no sentence to cut it from, or no definition, is skipped."""
    terms, cards, verbs = sources or _sources()
    items = []
    for term, number in terms.items():
        card = cards.get(term)
        if card is None:
            continue
        if kind == "gap":
            examples = json.loads(card["examples"] or "[]")
            example = next((e for e in examples if e.get("en")), None)
            gap = _blank(example["en"], term, verbs) if example else None
            if gap:
                items.append({"id": f"g{card['id']}", "unit": number, "word_id": card["id"],
                              "answer": term, "prompt": gap, "uk": card["translation"],
                              "sentence_uk": example.get("uk", "")})
        elif card["definition"]:
            items.append({"id": f"c{card['id']}", "unit": number, "word_id": card["id"],
                          "answer": term, "prompt": _mask(card["definition"], term, verbs),
                          "pos": card["part_of_speech"], "uk": card["translation"]})
    return items


def _stored(kind: str) -> list[dict]:
    """The written-down exercises of one kind. The name an answer is kept under
    is stored with the exercise, so rewording one does not lose its answer."""
    return [{"id": row["item"], "unit": row["unit"],
             "prompt": row["prompt"], "options": json.loads(row["options"] or "[]"),
             "answer": json.loads(row["answer"]) if kind == "pick2" else row["answer"],
             "note": row["note"]}
            for row in db.query(
                "SELECT item, unit, prompt, options, answer, note FROM book_exercises "
                "WHERE kind = ? ORDER BY unit, position", (kind,))]


def _all(kind: str, sources: tuple | None = None, done: dict | None = None) -> list[dict]:
    """Every item of one kind with its answer. The overview goes through all the
    kinds, so it reads what they share once and passes it in."""
    items = _generated(kind, sources) if kind in GENERATED else _stored(kind)
    if done is None:
        done = _answers()
    for item in items:
        item["given"] = done.get(item["id"])
    return items


def _tally(items: list[dict]) -> dict:
    answered = [i for i in items if i["given"]]
    return {"total": len(items), "answered": len(answered),
            "right": sum(1 for i in answered if i["given"]["state"] == "right")}


def overview() -> dict:
    """Each kind of exercise, with how far she has got through all of it."""
    sources, done = _sources(), _answers()
    terms, cards, _ = sources
    return {"kinds": {kind: _tally(_all(kind, sources, done)) for kind in KINDS},
            "words": len(terms), "have": len(cards)}


SHEET = 20


def sheet(kind: str, size: int = SHEET) -> dict:
    """A sheet of one kind of exercise, drawn from the whole book.

    What she has never seen comes first, in a random order; then what she got
    wrong or looked up, the longest ago first; what she already got right only
    comes back once everything else has been done. Every item on the sheet
    starts blank: the earlier answer only decides when it comes back."""
    if kind not in KINDS:
        raise ValueError(kind)
    items = _all(kind)
    fresh = [i for i in items if not i["given"]]
    random.shuffle(fresh)
    missed = sorted((i for i in items if i["given"] and i["given"]["state"] != "right"),
                    key=lambda i: i["given"]["at"])
    known = sorted((i for i in items if i["given"] and i["given"]["state"] == "right"),
                   key=lambda i: i["given"]["at"])
    chosen = (fresh + missed + known)[:size]
    progress = _tally(items)
    for item in chosen:
        item["given"] = None
    out = {"kind": kind, "items": chosen, "progress": progress}
    if kind == "gap":
        out["bank"] = sorted({i["answer"] for i in chosen}, key=str.lower)
    return out


def save_answer(number: int, kind: str, item: str, typed: str, state: str) -> None:
    """Keep one answer. Answering again replaces it, so a second time through
    is a fresh result rather than a second row."""
    known = (kind == "domake" if number == NO_UNIT else db.query(
        "SELECT 1 FROM book_words WHERE unit = ? UNION SELECT 1 FROM book_exercises WHERE unit = ?",
        (number, number)))
    if not known:
        raise KeyError(number)
    if kind not in KINDS or state not in ("right", "wrong", "shown"):
        raise ValueError(kind if kind not in KINDS else state)
    db.execute(
        "INSERT INTO book_answers (item, unit, kind, typed, state, at) "
        "VALUES (?, ?, ?, ?, ?, datetime('now', 'localtime')) "
        "ON CONFLICT (item) DO UPDATE SET typed = excluded.typed, "
        "  state = excluded.state, at = excluded.at",
        (item[:40], number, kind, typed[:400], state))
