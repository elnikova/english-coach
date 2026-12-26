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
    known = {row["key"] for row in db.query("SELECT key FROM tip_known")}
    for row in db.query("SELECT key, topic_key, title, text, examples FROM tips ORDER BY position, id"):
        tips.setdefault(row["topic_key"], []).append(
            {"key": row["key"], "known": row["key"] in known, "title": row["title"],
             "text": row["text"], "examples": json.loads(row["examples"])})
    return {"groups": [
        {"key": row["key"], "title": row["title"], "note_uk": row["note"], "tips": tips[row["key"]]}
        for row in db.query("SELECT key, title, note FROM tip_topics ORDER BY position, id")
        if row["key"] in tips]}


def set_known(key: str, known: bool) -> bool:
    """Mark a tip as known, or put it back among those to learn. False when
    there is no such tip. Saying the same thing twice changes nothing."""
    if not db.query("SELECT 1 FROM tips WHERE key = ?", (key,)):
        return False
    if known:
        db.execute("INSERT OR IGNORE INTO tip_known (key) VALUES (?)", (key,))
    else:
        db.execute("DELETE FROM tip_known WHERE key = ?", (key,))
    return True
