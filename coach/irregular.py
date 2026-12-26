"""The irregular verbs, grouped by what the forms actually do.

An alphabetical table is the usual way to print these and the worst way to
learn them: put, cut and shut behave identically and sit three pages apart.
Here they are grouped by pattern, easiest first, so the shape of a verb is
the thing you remember.

The verbs and their groups are in the database, put there by seed.py.
"""

from . import db


def listing() -> dict:
    """The groups, with a mark on every verb that is already a card."""
    have = {row["term_key"] for row in
            db.query("SELECT term_key FROM words WHERE term_key <> ''")}
    verbs: dict[str, list[dict]] = {}
    for row in db.query("SELECT group_key, base, past, participle, translation, note"
                        " FROM irregular_verbs ORDER BY position, id"):
        verbs.setdefault(row["group_key"], []).append(
            {"base": row["base"], "past": row["past"], "participle": row["participle"],
             "uk": row["translation"], "note": row["note"],
             "known": db.normalize_term(row["base"]) in have})
    groups = [{"key": row["key"], "title": row["title"], "note_uk": row["note"],
               "verbs": verbs.get(row["key"], [])}
              for row in db.query("SELECT key, title, note FROM verb_groups ORDER BY position, id")]
    shown = [verb for group in groups for verb in group["verbs"]]
    return {"groups": groups, "total": len(shown), "known": sum(v["known"] for v in shown)}


def forms() -> dict:
    """base -> its past and participle."""
    return {row["base"]: (row["past"], row["participle"]) for row in
            db.query("SELECT base, past, participle FROM irregular_verbs ORDER BY position, id")}
