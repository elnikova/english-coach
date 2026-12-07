"""The morning warm-up: one sheet of gap-fill exercises, built from your own cards.

Everything else in the app asks you to recognise a word — pick the translation,
pick the missing word from four. This asks you to produce it: you type the
answer yourself, with nothing to choose from. That is the part a vocabulary of
a thousand recognised words does not train.

No request to the model. The exercises come out of the vocabulary itself, which
means they cost nothing, never run into the free limit, and work with the laptop
off. The sheet is seeded with the date, so it is the same all day however often
the page is reloaded, and a different one tomorrow.
"""

import json
import random
import re
from datetime import date

SIZE = 15

PREPOSITIONS = [
    "about", "of", "on", "in", "for", "to", "with", "at", "from",
    "into", "through", "over", "after", "off", "up", "down", "by", "as",
]
COMMON_VERBS = ["get", "go", "come", "make", "take", "do", "have", "put", "keep", "give"]

# A term that is only a preposition, or starts with one, teaches nothing here
_SKIP_FIRST = {"a", "an", "the"}


def _normal(text: str) -> str:
    """For comparing a typed answer with the expected one."""
    text = str(text or "").strip().lower().replace("’", "'")
    text = re.sub(r"[.,!?;:\"]+$", "", text)
    return " ".join(text.split())


def is_right(typed: str, answers: list[str]) -> bool:
    """Forgiving on case, spaces and a trailing full stop — strict on the word."""
    got = _normal(typed)
    return bool(got) and any(got == _normal(a) for a in answers)


def _split(sentence: str, term: str) -> tuple[str, str] | None:
    """The sentence in two, around the first place the term appears."""
    found = re.search(r"(?<![\w-])" + re.escape(term) + r"(?![\w-])", sentence, re.IGNORECASE)
    if not found:
        return None
    return sentence[:found.start()].rstrip(), sentence[found.end():].lstrip()


def _examples(word: dict) -> list[dict]:
    raw = word.get("examples")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except ValueError:
            raw = []
    return [e for e in (raw or []) if isinstance(e, dict) and e.get("en")]


def _awkward(term: str) -> bool:
    """Terms that make a nonsense gap: patterns with a hole already in them."""
    return "..." in term or "\u2026" in term or "/" in term


def _mask(hint: str, answers: list[str]) -> str:
    """Keep the answer out of its own clue.

    A translation often spells the phrase out — "наполягати на чомусь (insist
    on + -ing)" — and printed under the gap that is not a hint, it is the
    answer.
    """
    text = str(hint or "")
    for answer in sorted(answers, key=len, reverse=True):
        if not answer.strip():
            continue
        text = re.sub(r"(?<![\w-])" + re.escape(answer) + r"(?![\w-])", "…", text,
                      flags=re.IGNORECASE)
    return " ".join(text.split())


def _item(kind, word, before, after, answers, hint="", box=None):
    """before and after are the two halves of the line; the gap between them is
    where the answer goes. No underscores: the box on the page is the gap."""
    return {"id": f"{kind}-{word['id']}", "kind": kind,
            "before": before, "after": after,
            "answers": answers, "hint": _mask(hint, answers), "box": box or [],
            "word_id": word["id"], "term": word["term"]}


# --- the five kinds, each reading the vocabulary and offering what it can ---

def _preposition_items(words):
    """waiting ______  →  for. The preposition is the whole point of the phrase."""
    out = []
    for word in words:
        parts = word["term"].split()
        if len(parts) < 2 or parts[0].lower() in _SKIP_FIRST or _awkward(word["term"]):
            continue
        last = parts[-1].lower()
        if last not in PREPOSITIONS or parts[-2].lower() in PREPOSITIONS:
            continue
        out.append(_item("preposition", word, " ".join(parts[:-1]), "", [last],
                         word.get("translation", "")))
    return out


def _verb_items(words):
    """______ rid of  →  get. With the verbs in a box, as a worksheet has them."""
    out = []
    for word in words:
        parts = word["term"].split()
        if len(parts) < 2 or _awkward(word["term"]):
            continue
        first = parts[0].lower()
        if first not in COMMON_VERBS:
            continue
        out.append(_item("verb", word, "", " ".join(parts[1:]), [first],
                         word.get("translation", ""), COMMON_VERBS))
    return out


def _unit_items(words):
    """______ of flowers  →  bunch. The partitive, with the units in a box."""
    found, units = [], set()
    for word in words:
        match = re.match(r"^an?\s+([a-z-]+)\s+of\s+(.+)$", word["term"].strip(), re.IGNORECASE)
        if not match:
            continue
        units.add(match.group(1).lower())
        found.append((word, match.group(1).lower(), match.group(2)))
    box = sorted(units)
    return [_item("unit", word, "a", f"of {rest}", [unit],
                  word.get("translation", ""), box)
            for word, unit, rest in found]


def _sentence_items(words):
    """The word taken out of a sentence it really appears in."""
    out = []
    for word in words:
        for example in _examples(word):
            halves = _split(example["en"], word["term"])
            if halves:
                out.append(_item("sentence", word, halves[0], halves[1], [word["term"]],
                                 example.get("uk") or word.get("translation", "")))
                break
    return out


def _translation_items(words):
    """The Ukrainian side, to be written in English. Production, with no crutch.

    Several cards can share a translation — "загалом" is by and large, in
    general and on the whole. Marking two of the three wrong would teach the
    opposite of the truth, so every card with that meaning is accepted. Where
    more than three share it, the prompt is too vague to ask at all.
    """
    by_meaning: dict[str, list[dict]] = {}
    for word in words:
        meaning = _normal(word.get("translation", ""))
        if meaning and 2 < len(word["term"]) and len(meaning) < 60 and not _awkward(word["term"]):
            by_meaning.setdefault(meaning, []).append(word)

    out = []
    for group in by_meaning.values():
        if len(group) > 3:
            continue
        answers = [w["term"] for w in group]
        for word in group:
            out.append(_item("translation", word, word["translation"], "", answers,
                             word.get("part_of_speech", "")))
    return out


_DRAWN_GAP = re.compile(r"_{2,}")


def upgrade(items: list[dict]) -> list[dict] | None:
    """Bring a sheet saved by an older build into the shape the page draws.

    Sheets are kept for the whole day, so one started in the morning outlives
    a change to this file. The older shape held a single `prompt` with the gap
    drawn in underscores; the page now puts the box in the gap itself and needs
    the two halves apart. Converting keeps the item ids, and with them the
    answers already given. None means the sheet cannot be read and has to be
    built again.
    """
    out, changed = [], False
    for item in items:
        if item.get("before") is not None and item.get("after") is not None:
            out.append(item)
            continue
        prompt = str(item.get("prompt") or "")
        # Most kinds drew the gap; the Ukrainian one never did — there the
        # whole prompt is the clue and the answer went at the end.
        halves = _DRAWN_GAP.split(prompt, 1) if _DRAWN_GAP.search(prompt) else [prompt, ""]
        if not (halves[0].strip() or halves[1].strip()):
            return None
        item = {k: v for k, v in item.items() if k != "prompt"}
        item["before"], item["after"] = halves[0].strip(), halves[1].strip()
        out.append(item)
        changed = True
    return out if changed else items


BUILDERS = {
    "preposition": _preposition_items,
    "verb": _verb_items,
    "unit": _unit_items,
    "sentence": _sentence_items,
    "translation": _translation_items,
}
# How many of each a full sheet would like. Short of material, the others grow.
# Only the collocation kinds for now: the phrase is the unit worth drilling.
# The other two builders stay ready above, for when whole sentences are wanted.
WANTED = {"preposition": 7, "verb": 5, "unit": 3}


def build(words: list[dict], day: str | None = None, seen: set[int] | None = None,
          size: int = SIZE, seed_extra: str = "") -> list[dict]:
    """One day's sheet. The same every time for the same day and vocabulary.

    seed_extra changes the draw without changing the day, for a second sheet
    once the first one is done.
    """
    day = day or date.today().isoformat()
    seen = seen or set()
    usable = [w for w in words if not w.get("learned") and w.get("term")]
    rand = random.Random(f"{day}:{len(usable)}:{seed_extra}")

    pools = {}
    for kind in WANTED:
        builder = BUILDERS[kind]
        items = builder(usable)
        # Words not drilled in the last couple of weeks come first
        fresh = [i for i in items if i["word_id"] not in seen]
        rand.shuffle(fresh)
        old = [i for i in items if i["word_id"] in seen]
        rand.shuffle(old)
        pools[kind] = fresh + old

    sheet, used_words = [], set()

    def take(kind, how_many):
        taken = 0
        while taken < how_many and pools[kind]:
            item = pools[kind].pop(0)
            if item["word_id"] in used_words:
                continue
            used_words.add(item["word_id"])
            sheet.append(item)
            taken += 1
        return taken

    for kind, how_many in WANTED.items():
        take(kind, how_many)
    # Whatever is still missing, fill from whichever kind has the most left
    while len(sheet) < size:
        kind = max(pools, key=lambda k: len(pools[k]))
        if not pools[kind] or not take(kind, 1):
            break

    # Group the kinds together, the way a worksheet is laid out
    order = list(WANTED)
    sheet.sort(key=lambda i: order.index(i["kind"]))
    return sheet[:size]


TITLES = {
    "preposition": "Finish the phrase",
    "verb": "Which verb?",
    "unit": "How much, how many",
    "sentence": "The missing word",
    "translation": "Say it in English",
}
NOTES = {
    "preposition": "Type the preposition that belongs at the end.",
    "verb": "One verb from the box fits each line.",
    "unit": "One word from the box fits each line.",
    "sentence": "Type the word that was taken out.",
    "translation": "Write the English for the Ukrainian.",
}
