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

from coach import book_data, db, irregular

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


KINDS = ("gap", "clue", "choose", "pick2", "puzzle")
GENERATED = ("gap", "clue")        # built from the cards every time they are asked for
STORED = ("choose", "pick2", "puzzle")   # the book's own, which no card can produce


def _answers(number: int) -> dict:
    """What she has already answered in this unit, by item id."""
    return {row["item"]: {"typed": row["typed"], "state": row["state"], "at": row["at"]}
            for row in db.query(
                "SELECT item, typed, state, at FROM book_answers WHERE unit = ?", (number,))}


def _key(unit: int, kind: str, position: int) -> str:
    """An exercise's name for an answer. Built from where it sits in the book,
    not from a row number, so correcting the data file keeps the answers."""
    return f"x{unit}-{kind}-{position}"


def seed() -> int:
    """Copy the book's exercises into the database, replacing what is there.
    Cheap and idempotent: it runs when the count no longer matches."""
    rows = []
    for unit, stem, options, right in book_data.CHOOSE:
        rows.append((unit, "choose", stem, options, options[right]))
    for unit, words, pair in book_data.PICK2:
        rows.append((unit, "pick2", book_data.PICK2_ASKS.get(unit, "Which two belong together?"),
                     words, list(pair)))
    for unit, sentence, answer in book_data.PUZZLE:
        rows.append((unit, "puzzle", sentence, [], answer))

    have = db.query("SELECT COUNT(*) n FROM book_exercises")[0]["n"]
    if have == len(rows):
        return 0
    db.execute("DELETE FROM book_exercises")
    position = {}
    for unit, kind, prompt, options, answer in rows:
        position[(unit, kind)] = position.get((unit, kind), 0) + 1
        db.execute(
            "INSERT INTO book_exercises (unit, kind, position, prompt, options, answer) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (unit, kind, position[(unit, kind)], prompt,
             json.dumps(options, ensure_ascii=False),
             json.dumps(answer, ensure_ascii=False) if kind == "pick2" else answer))
    return len(rows)


def _stored(number: int) -> dict:
    """The book's own exercises, as they were read off the page."""
    out = {kind: [] for kind in STORED}
    for row in db.query(
            "SELECT id, kind, position, prompt, options, answer FROM book_exercises "
            "WHERE unit = ? ORDER BY kind, position", (number,)):
        if row["kind"] not in out:
            continue
        answer = row["answer"]
        out[row["kind"]].append({
            "id": _key(number, row["kind"], row["position"]), "position": row["position"],
            "prompt": row["prompt"], "options": json.loads(row["options"] or "[]"),
            "answer": json.loads(answer) if row["kind"] == "pick2" else answer})
    return out


def unit(number: int) -> dict:
    """One unit: every drill, with the answers she has already given."""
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
        example = next((e for e in examples if e.get("en")), None)
        gap = _blank(example["en"], term) if example else None
        if gap:
            gaps.append({"id": f"g{card['id']}", "word_id": card["id"], "answer": term,
                         "prompt": gap, "uk": card["translation"],
                         "sentence_uk": example.get("uk", "")})
        if card["definition"]:
            clues.append({"id": f"c{card['id']}", "word_id": card["id"], "answer": term,
                          "prompt": _mask(card["definition"], term),
                          "pos": card["part_of_speech"],
                          "uk": card["translation"]})
    drills = {"gap": gaps, "clue": clues, **_stored(number)}
    done = _answers(number)
    for items in drills.values():
        for item in items:
            item["given"] = done.get(item["id"])
    return {"unit": number, "bank": bank, "missing": without,
            "progress": progress(number, drills), **drills}


def progress(number: int, drills: dict | None = None) -> dict:
    """How far each drill of the unit has got. Counted from the answers
    themselves, so it is the same number wherever it is shown."""
    if drills is None:
        drills = {"gap": [], "clue": [], **_stored(number)}
        cards = _cards()
        terms = BY_UNIT.get(number, [])
        for term in terms:
            card = cards.get(term)
            if not card:
                continue
            examples = json.loads(card["examples"] or "[]")
            sentence = next((e["en"] for e in examples if e.get("en")), "")
            if sentence and _blank(sentence, term):
                drills["gap"].append({"id": f"g{card['id']}"})
            if card["definition"]:
                drills["clue"].append({"id": f"c{card['id']}"})
        done = _answers(number)
        for items in drills.values():
            for item in items:
                item["given"] = done.get(item["id"])
    out = {}
    for kind, items in drills.items():
        answered = [i for i in items if i.get("given")]
        out[kind] = {"total": len(items), "answered": len(answered),
                     "right": sum(1 for i in answered if i["given"]["state"] == "right"),
                     "shown": sum(1 for i in answered if i["given"]["state"] == "shown")}
    return out


def listing() -> dict:
    """All 30 units, with how much of each is known and how far it is answered."""
    cards = _cards()
    counts = {}
    for row in db.query(
            "SELECT unit, kind, COUNT(*) n, SUM(state = 'right') correct "
            "FROM book_answers GROUP BY unit, kind"):
        counts[(row["unit"], row["kind"])] = (row["n"], row["correct"] or 0)
    sizes = {}
    for row in db.query(
            "SELECT unit, kind, COUNT(*) n FROM book_exercises GROUP BY unit, kind"):
        sizes[(row["unit"], row["kind"])] = row["n"]
    units = []
    for number, terms in UNITS:
        have = [t for t in terms if t in cards]
        learned = sum(1 for t in have if cards[t]["learned"])
        drills = {}
        for kind in KINDS:
            total = (len(have) if kind in GENERATED else sizes.get((number, kind), 0))
            if not total:
                continue
            answered, right = counts.get((number, kind), (0, 0))
            drills[kind] = {"total": total, "answered": answered, "right": right}
        units.append({"unit": number, "words": len(terms), "have": len(have),
                      "learned": learned, "drills": drills})
    return {"units": units, "words": len(TERMS), "have": len(cards),
            "exercises": sum(sizes.values())}


def save_answer(number: int, kind: str, item: str, typed: str, state: str) -> dict:
    """Keep one answer. Answering again replaces it, so a second run through
    the drill is a fresh result rather than a second row."""
    if number not in BY_UNIT:
        raise KeyError(number)
    if kind not in KINDS or state not in ("right", "wrong", "shown"):
        raise ValueError(kind if kind not in KINDS else state)
    db.execute(
        "INSERT INTO book_answers (item, unit, kind, typed, state, at) "
        "VALUES (?, ?, ?, ?, ?, datetime('now', 'localtime')) "
        "ON CONFLICT (item) DO UPDATE SET typed = excluded.typed, "
        "  state = excluded.state, at = excluded.at",
        (item[:40], number, kind, typed[:400], state))
    return progress(number)


def clear(number: int, kind: str) -> dict:
    """Wipe one drill of one unit, to go through it again from nothing."""
    if number not in BY_UNIT:
        raise KeyError(number)
    if kind not in KINDS:
        raise ValueError(kind)
    db.execute("DELETE FROM book_answers WHERE unit = ? AND kind = ?", (number, kind))
    return progress(number)
