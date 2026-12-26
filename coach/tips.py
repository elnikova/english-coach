"""The Tips page: short rules worth keeping at hand.

What goes in here is decided by Dasha, so nothing is made up to fill it: an
empty list is a page that says it is empty. Everything is written down in this
file, so the page needs no model and no quota.

A topic is (key, title, note in Ukrainian, tips).
A tip is (title, explanation, examples).
An example is (right, note, wrong): the note is a translation or a remark, and
wrong is the version to avoid. Either can be an empty string.
"""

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
