"""Exercises built on *4000 Essential English Words*, Book 1.

The book groups its 600 words into 30 units of 20. Each unit's words are listed
here; everything shown to the learner — the clue, the sentence, the answer — is
read from her own cards, so an edited card changes the exercise with it.

The units are kept only to name an answer and to say where an exercise
comes from; she practises one kind of exercise at a time, across the whole
book, a sheet of twenty at a go. Two kinds are built from her cards:

  gap   the word is cut out of the sentence the book gives for it, and the
        unit's words are offered as a word bank, the way the book does it.
  clue  the book's own definition, with the word to be named. This is the
        book's crossword, without the grid.
"""

import json
import random
import re
from contextlib import closing

from coach import book_data, collocations, db, irregular

UNITS = []

BY_UNIT = {unit: terms for unit, terms in UNITS}
TERMS = {term: unit for unit, terms in UNITS for term in terms}


def _cards() -> dict:
    """Every book word that still has a card, by term. A word she keeps under a
    longer name ('the former') is found by its lookup key, which drops the
    article, so the unit is not left with a hole."""
    columns = ("SELECT id, term, term_key, translation, definition, examples, "
               "transcription, part_of_speech, learned FROM words WHERE ")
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


KINDS = ("gap", "clue", "choose", "pick2", "puzzle", "domake")
GENERATED = ("gap", "clue")        # built from the cards every time they are asked for
STORED = ("choose", "pick2", "puzzle", "domake")   # written down, not derived from a card

# Everything here is held in one table, and a row says which unit of the book
# it came from. The do/make pairs come from no unit, so they are filed under 0.
NO_UNIT = 0
GAP = "____ "           # stands for the verb in front of a do/make phrase


def _key(unit: int, kind: str, position: int, prompt: str) -> str:
    """An exercise's name for an answer. Built from where it sits in the book,
    not from a row number, so correcting the data file keeps the answers.
    The do/make list is ours and grows, so there a position would hand one
    pair's answer to its neighbour: the phrase itself is the name."""
    if kind == "domake":
        return f"x{unit}-{kind}-{prompt.removeprefix(GAP)}"
    return f"x{unit}-{kind}-{position}"


def seed() -> int:
    """Copy the book's exercises into the database, replacing what is there.
    Cheap and idempotent: it writes only when something in them differs."""
    rows = []
    for unit, stem, options, right in book_data.CHOOSE:
        rows.append((unit, "choose", stem, options, options[right], ""))
    for unit, words, pair in book_data.PICK2:
        rows.append((unit, "pick2", book_data.PICK2_ASKS.get(unit, "Which two belong together?"),
                     words, list(pair), ""))
    for unit, sentence, answer in book_data.PUZZLE:
        rows.append((unit, "puzzle", sentence, [], answer, ""))
    for verb, phrase, uk in collocations.DO_MAKE:
        rows.append((NO_UNIT, "domake", GAP + phrase, ["do", "make"], verb, uk))

    position, wanted = {}, []
    for unit, kind, prompt, options, answer, note in rows:
        position[(unit, kind)] = position.get((unit, kind), 0) + 1
        wanted.append((unit, kind, position[(unit, kind)], prompt,
                       json.dumps(options, ensure_ascii=False),
                       json.dumps(answer, ensure_ascii=False) if kind == "pick2" else answer,
                       note))

    columns = "unit, kind, position, prompt, options, answer, note"
    # One transaction: a restart in the middle must not leave half the exercises
    with closing(db.connect()) as conn, conn:
        have = [tuple(row) for row in conn.execute(f"SELECT {columns} FROM book_exercises")]
        if sorted(have) == sorted(wanted):
            return 0
        conn.execute("DELETE FROM book_exercises")
        conn.executemany(
            f"INSERT INTO book_exercises ({columns}) VALUES (?, ?, ?, ?, ?, ?, ?)", wanted)
    return len(wanted)


def _answers() -> dict:
    """Everything she has answered, by item id."""
    return {row["item"]: {"typed": row["typed"], "state": row["state"], "at": row["at"]}
            for row in db.query("SELECT item, typed, state, at FROM book_answers")}


def _generated(kind: str) -> list[dict]:
    """The drills built from her cards, for every book word that has one. A
    word with no sentence to cut it from, or no definition, is skipped."""
    cards = _cards()
    items = []
    for term, number in TERMS.items():
        card = cards.get(term)
        if card is None:
            continue
        if kind == "gap":
            examples = json.loads(card["examples"] or "[]")
            example = next((e for e in examples if e.get("en")), None)
            gap = _blank(example["en"], term) if example else None
            if gap:
                items.append({"id": f"g{card['id']}", "unit": number, "word_id": card["id"],
                              "answer": term, "prompt": gap, "uk": card["translation"],
                              "sentence_uk": example.get("uk", "")})
        elif card["definition"]:
            items.append({"id": f"c{card['id']}", "unit": number, "word_id": card["id"],
                          "answer": term, "prompt": _mask(card["definition"], term),
                          "pos": card["part_of_speech"], "uk": card["translation"]})
    return items


def _stored(kind: str) -> list[dict]:
    """The book's own exercises of one kind, as they were read off the page."""
    return [{"id": _key(row["unit"], kind, row["position"], row["prompt"]), "unit": row["unit"],
             "prompt": row["prompt"], "options": json.loads(row["options"] or "[]"),
             "answer": json.loads(row["answer"]) if kind == "pick2" else row["answer"],
             "note": row["note"]}
            for row in db.query(
                "SELECT unit, position, prompt, options, answer, note FROM book_exercises "
                "WHERE kind = ? ORDER BY unit, position", (kind,))]


def _all(kind: str) -> list[dict]:
    items = _generated(kind) if kind in GENERATED else _stored(kind)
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
    return {"kinds": {kind: _tally(_all(kind)) for kind in KINDS},
            "words": len(TERMS), "have": len(_cards())}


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
    if number not in BY_UNIT and not (number == NO_UNIT and kind == "domake"):
        raise KeyError(number)
    if kind not in KINDS or state not in ("right", "wrong", "shown"):
        raise ValueError(kind if kind not in KINDS else state)
    db.execute(
        "INSERT INTO book_answers (item, unit, kind, typed, state, at) "
        "VALUES (?, ?, ?, ?, ?, datetime('now', 'localtime')) "
        "ON CONFLICT (item) DO UPDATE SET typed = excluded.typed, "
        "  state = excluded.state, at = excluded.at",
        (item[:40], number, kind, typed[:400], state))
