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


def _blank(sentence: str, term: str) -> str | None:
    """Replace the whole term in a sentence with a gap, or None if it is not there."""
    pattern = re.compile(r"(?<![\w-])" + re.escape(term) + r"(?![\w-])", re.IGNORECASE)
    if not pattern.search(sentence):
        return None
    return pattern.sub("______", sentence, count=1)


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


def _item(kind, word, prompt, answers, hint="", box=None):
    return {"id": f"{kind}-{word['id']}", "kind": kind, "prompt": prompt,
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
        out.append(_item("preposition", word,
                         " ".join(parts[:-1]) + " ______", [last],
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
        out.append(_item("verb", word,
                         "______ " + " ".join(parts[1:]), [first],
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
    return [_item("unit", word, f"a ______ of {rest}", [unit],
                  word.get("translation", ""), box)
            for word, unit, rest in found]


def _sentence_items(words):
    """The word taken out of a sentence it really appears in."""
    out = []
    for word in words:
        for example in _examples(word):
            gapped = _blank(example["en"], word["term"])
            if gapped and gapped != example["en"]:
                out.append(_item("sentence", word, gapped, [word["term"]],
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
            out.append(_item("translation", word, word["translation"], answers,
                             word.get("part_of_speech", "")))
    return out


BUILDERS = {
    "preposition": _preposition_items,
    "verb": _verb_items,
    "unit": _unit_items,
    "sentence": _sentence_items,
    "translation": _translation_items,
}
# How many of each a full sheet would like. Short of material, the others grow.
WANTED = {"preposition": 4, "verb": 3, "unit": 2, "sentence": 4, "translation": 2}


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
    for kind, builder in BUILDERS.items():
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
    order = list(BUILDERS)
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
