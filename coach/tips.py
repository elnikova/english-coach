"""The Tips page: short rules worth keeping at hand.

What goes in here is decided by Dasha, so nothing is made up to fill it: with
no tips in the database the page says it is empty. They get there through
seed.py, and the page needs no model and no quota.
"""

import json

from . import db


def listing() -> dict:
    """The tips by topic, in the shape the page draws. A topic with no tips in
    it yet is left out: there would be nothing under its heading."""
    tips: dict[str, list[dict]] = {}
    for row in db.query("SELECT topic_key, title, text, examples FROM tips ORDER BY position, id"):
        tips.setdefault(row["topic_key"], []).append(
            {"title": row["title"], "text": row["text"], "examples": json.loads(row["examples"])})
    return {"groups": [
        {"key": row["key"], "title": row["title"], "note_uk": row["note"], "tips": tips[row["key"]]}
        for row in db.query("SELECT key, title, note FROM tip_topics ORDER BY position, id")
        if row["key"] in tips]}
