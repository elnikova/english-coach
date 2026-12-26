"""Tips and life hacks: short rules of thumb that save looking things up.

Not a grammar book. A tip earns its place by being quick to apply while
speaking or writing, or by naming a mistake Ukrainian speakers really make.
Everything is written down here, so the page needs no model and no quota.

A tip is (title, explanation, examples).
An example is (right, note, wrong): the note is a translation or a remark, and
wrong is the version to avoid — an empty string when there is nothing to avoid.
"""

TENSES = []

SMALL_WORDS = []

CALQUES = []

SOUND = []

SPELLING = []

WORK = []

LEARNING = []

GROUPS = []


def listing() -> dict:
    """The tips by topic, in the shape the page draws."""
    return {"groups": [
        {"key": key, "title": title, "note_uk": note,
         "tips": [{"title": name, "text": text,
                   "examples": [{"right": right, "note": remark, "wrong": wrong}
                                for right, remark, wrong in examples]}
                  for name, text, examples in tips]}
        for key, title, note, tips in GROUPS]}
