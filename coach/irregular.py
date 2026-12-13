"""The irregular verbs, grouped by what the forms actually do.

An alphabetical table is the usual way to print these and the worst way to
learn them: put, cut and shut behave identically and sit three pages apart.
Here they are grouped by pattern, easiest first, so the shape of a verb is
the thing you remember.

A verb is (base, past, participle, Ukrainian, note). The note is only there
when something about the verb catches people out.
"""

from . import db

# same in all three forms
SAME = []

# the second and third form are the same
PAST_SAME = []

# the first and third form are the same
BASE_SAME = []

# i - a - u: the pattern worth learning as a song
I_A_U = []

# everything else: three different forms
ALL_THREE = []

GROUPS = []


def listing() -> dict:
    """The groups, with a mark on every verb that is already a card."""
    have = {row["term_key"] for row in
            db.query("SELECT term_key FROM words WHERE term_key <> ''")}
    groups = []
    total = mine = 0
    for key, title, note_uk, verbs in GROUPS:
        rows = []
        for base, past, participle, uk, note in verbs:
            known = db.normalize_term(base) in have
            rows.append({"base": base, "past": past, "participle": participle,
                         "uk": uk, "note": note, "known": known})
            total += 1
            mine += known
        groups.append({"key": key, "title": title, "note_uk": note_uk, "verbs": rows})
    return {"groups": groups, "total": total, "known": mine}


def all_verbs() -> list[tuple]:
    return [verb for _, _, _, verbs in GROUPS for verb in verbs]
