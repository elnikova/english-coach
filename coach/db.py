"""SQLite database: materials, vocabulary and spaced repetition."""

import json
import os
import secrets
import sqlite3
import threading
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

DEFAULT_CATEGORIES = [
    "Code review", "Stand-up & meetings", "Interview", "Debugging",
    "Architecture", "DevOps", "Documentation", "Everyday", "Business", "Other",
]
FALLBACK_CATEGORY = "Other"  # words from a deleted category move here

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "coach.db"
KEEP_BACKUPS = 7  # how many daily copies of the database to keep


def use(path: str | Path) -> None:
    """Work with this database file. The uploads and the copies live beside it,
    so a second database never mixes its files with the first one's."""
    global DB, DATA, UPLOADS, BACKUPS
    DB = Path(path).expanduser().resolve()
    DATA = DB.parent
    UPLOADS = DATA / "uploads"
    BACKUPS = DATA / "backups"


use(os.getenv("COACH_DB", "").strip() or DEFAULT_DB)

SCHEMA = """
CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL,          -- text | image | pdf | file | files
    source_text TEXT DEFAULT '',
    file_name TEXT DEFAULT '',
    lesson TEXT NOT NULL,               -- JSON of the lesson the agent generated
    notes TEXT DEFAULT '',              -- the user's own notes
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    position INTEGER DEFAULT 100
);
CREATE TABLE IF NOT EXISTS collections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS word_collections (
    word_id INTEGER NOT NULL,
    collection_id INTEGER NOT NULL,
    PRIMARY KEY (word_id, collection_id)
);
CREATE TABLE IF NOT EXISTS agent_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,                -- one step of the assistant's plan
    status TEXT NOT NULL DEFAULT 'pending',   -- pending | done | failed
    result TEXT DEFAULT '',             -- what came of it, in the agent's words
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS warmups (
    day TEXT PRIMARY KEY,               -- one sheet a day, so it is the same all day
    items TEXT NOT NULL,                -- the exercises, as JSON
    answers TEXT NOT NULL DEFAULT '{}', -- what was typed, by item id
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS agent_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    note TEXT NOT NULL UNIQUE,          -- a standing rule the assistant keeps between sessions
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS trash (
    token TEXT PRIMARY KEY,             -- one-time key behind the Undo button
    kind TEXT NOT NULL,                 -- word | material | category | collection
    payload TEXT NOT NULL,              -- JSON of everything needed to restore it
    at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,                  -- YYYY-MM-DD in local time
    action TEXT NOT NULL,               -- learned | postponed | resumed
    word_id INTEGER,
    at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS book_exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    unit INTEGER NOT NULL,              -- unit of 4000 Essential English Words, Book 1
    kind TEXT NOT NULL,                 -- choose | pick2 | puzzle | domake
    position INTEGER NOT NULL,          -- the order the book prints them in
    prompt TEXT NOT NULL DEFAULT '',    -- the question, or empty when the options are whole sentences
    options TEXT NOT NULL DEFAULT '[]', -- JSON list; empty for an exercise that is typed
    answer TEXT NOT NULL,               -- the right option, or the word, or two words as JSON
    note TEXT NOT NULL DEFAULT '',      -- shown once the answer is in, never before
    item TEXT NOT NULL DEFAULT '',      -- its name in book_answers; set once and never changed
    UNIQUE (unit, kind, position)
);
CREATE TABLE IF NOT EXISTS book_words (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    term TEXT NOT NULL UNIQUE,          -- a word of the book; its card is looked up in words
    unit INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS verb_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS irregular_verbs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    group_key TEXT NOT NULL,            -- verb_groups.key
    base TEXT NOT NULL,
    past TEXT NOT NULL,
    participle TEXT NOT NULL,
    translation TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',      -- only when something about the verb catches people out
    position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tip_topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    topic_key TEXT NOT NULL,            -- tip_topics.key
    title TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    examples TEXT NOT NULL DEFAULT '[]',    -- JSON: [{"right", "note", "wrong"}]
    position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tip_known (
    key TEXT PRIMARY KEY,               -- tips.key; apart from tips, so seed.py never touches it
    at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS seed_applied (
    section TEXT NOT NULL,              -- the part of seed_data.json the record is in
    key TEXT NOT NULL,                  -- its key there
    row_id INTEGER,                     -- the row it became; gone from the table = deleted by hand
    source TEXT NOT NULL,               -- hash of the record as the file had it
    stored TEXT NOT NULL,               -- hash of the row as seed.py left it; empty = not ours to change
    at TEXT DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (section, key)
);
CREATE TABLE IF NOT EXISTS book_answers (
    item TEXT PRIMARY KEY,              -- g<word id> | c<word id> | x<exercise id>
    unit INTEGER NOT NULL,
    kind TEXT NOT NULL,                 -- gap | clue | choose | pick2 | puzzle | domake
    typed TEXT NOT NULL DEFAULT '',     -- what she answered, kept so the sheet reads the same tomorrow
    state TEXT NOT NULL,                -- right | wrong | shown
    at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS words (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    term TEXT NOT NULL UNIQUE COLLATE NOCASE,
    term_key TEXT DEFAULT '',            -- term without case, articles or hyphens: duplicate lookup
    transcription TEXT DEFAULT '',
    part_of_speech TEXT DEFAULT '',
    forms TEXT DEFAULT '',              -- the main forms of the word
    translation TEXT DEFAULT '',
    definition TEXT DEFAULT '',
    level TEXT DEFAULT 'B1',
    category TEXT DEFAULT 'Other',
    examples TEXT DEFAULT '[]',         -- JSON: [{"en": ..., "uk": ...}]
    family TEXT DEFAULT '[]',           -- JSON: related words in other parts of speech
    synonyms TEXT DEFAULT '[]',         -- JSON: synonyms
    note TEXT DEFAULT '',               -- the user's own note on the word
    material_id INTEGER,
    learned INTEGER DEFAULT 0,          -- 1 = learned: the card is out of the review deck
    favorite INTEGER DEFAULT 0,         -- 1 = favourite: its own deck in reviews
    reps INTEGER DEFAULT 0,             -- how many times in a row it was put off
    interval_days REAL DEFAULT 0,
    ease REAL DEFAULT 2.5,
    due TEXT DEFAULT (date('now', 'localtime')),
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
"""

# Indexes for the queries that run most often: today's queue, the decks,
# the category filter, duplicate lookup and collection membership.
INDEXES = """
CREATE INDEX IF NOT EXISTS words_term_key ON words(term_key);
CREATE INDEX IF NOT EXISTS words_due ON words(learned, due);
CREATE INDEX IF NOT EXISTS words_favorite ON words(favorite, learned);
CREATE INDEX IF NOT EXISTS words_category ON words(category);
CREATE INDEX IF NOT EXISTS word_collections_collection ON word_collections(collection_id);
CREATE INDEX IF NOT EXISTS activity_day ON activity(day);
CREATE UNIQUE INDEX IF NOT EXISTS book_exercises_item ON book_exercises(item);
"""


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    UPLOADS.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB, timeout=10)
    conn.row_factory = sqlite3.Row
    # Phone and laptop can arrive at the same time: let a write wait its turn
    # instead of failing with “database is locked”.
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init() -> None:
    # WAL: reading does not block writing or the other way round. The mode is
    # stored in the file, so it is set once, outside a transaction.
    with closing(connect()) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    with closing(connect()) as conn, conn:
        conn.executescript(SCHEMA)
        # Migration for databases made before the forms column existed
        exercise_columns = {row["name"] for row in
                            conn.execute("PRAGMA table_info(book_exercises)")}
        if "note" not in exercise_columns:
            conn.execute("ALTER TABLE book_exercises ADD COLUMN note TEXT NOT NULL DEFAULT ''")
        if "item" not in exercise_columns:
            conn.execute("ALTER TABLE book_exercises ADD COLUMN item TEXT NOT NULL DEFAULT ''")
            # The names the answers are already kept under: a do/make pair goes by
            # its phrase (what follows "____ "), the book's own by their place in it
            conn.execute("UPDATE book_exercises SET item = 'x' || unit || '-' || kind || '-' ||"
                         " CASE kind WHEN 'domake' THEN substr(prompt, 6) ELSE position END")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(words)")}
        if "forms" not in columns:
            conn.execute("ALTER TABLE words ADD COLUMN forms TEXT DEFAULT ''")
        if "family" not in columns:
            conn.execute("ALTER TABLE words ADD COLUMN family TEXT DEFAULT '[]'")
        if "note" not in columns:
            conn.execute("ALTER TABLE words ADD COLUMN note TEXT DEFAULT ''")
        if "synonyms" not in columns:
            conn.execute("ALTER TABLE words ADD COLUMN synonyms TEXT DEFAULT '[]'")
        if "learned" not in columns:
            conn.execute("ALTER TABLE words ADD COLUMN learned INTEGER DEFAULT 0")
        if "favorite" not in columns:
            conn.execute("ALTER TABLE words ADD COLUMN favorite INTEGER DEFAULT 0")
        if "term_key" not in columns:
            conn.execute("ALTER TABLE words ADD COLUMN term_key TEXT DEFAULT ''")
        # The book drills kept one best score a unit before every answer was
        # stored; the per-item answers say the same and more.
        conn.execute("DROP TABLE IF EXISTS book_scores")
        material_columns = {row["name"] for row in conn.execute("PRAGMA table_info(materials)")}
        if "notes" not in material_columns:
            conn.execute("ALTER TABLE materials ADD COLUMN notes TEXT DEFAULT ''")
        # Lookup keys for cards added before term_key existed
        missing = conn.execute(
            "SELECT id, term FROM words WHERE term_key IS NULL OR term_key = ''").fetchall()
        if missing:
            conn.executemany("UPDATE words SET term_key = ? WHERE id = ?",
                             [(normalize_term(row["term"]), row["id"]) for row in missing])
        conn.executescript(INDEXES)
        # First run: fill the category list with the defaults
        if not conn.execute("SELECT 1 FROM categories LIMIT 1").fetchone():
            conn.executemany("INSERT INTO categories (name, position) VALUES (?,?)",
                             [(name, i) for i, name in enumerate(DEFAULT_CATEGORIES)])
        # Repair memberships left behind by older versions, so the counts in the
        # collection list match what is really in them.
        conn.execute("DELETE FROM word_collections WHERE word_id NOT IN (SELECT id FROM words)"
                     " OR collection_id NOT IN (SELECT id FROM collections)")


# ---------- Trash: every deletion can be undone ----------

TRASH_KEEP_HOURS = 24


def _to_trash(kind: str, payload: dict) -> str:
    """Store everything needed to restore it and return the key for Undo."""
    token = secrets.token_hex(8)
    execute("INSERT INTO trash (token, kind, payload) VALUES (?,?,?)",
            (token, kind, json.dumps(payload, ensure_ascii=False)))
    execute("DELETE FROM trash WHERE at < datetime('now', 'localtime', ?)",
            (f"-{TRASH_KEEP_HOURS} hours",))
    return token


class RestoreConflict(Exception):
    """Something with the same name is back, so the old copy cannot return.

    Undo must never be the thing that deletes your work: if a card, category or
    collection with that name exists again, bringing the old one back would
    overwrite the new one, so the restore stops and says so.
    """


def _reinsert(table: str, row: dict) -> int:
    """Put a row back and return the id it ended up with.

    Plain INSERT, never INSERT OR REPLACE: on a unique clash REPLACE deletes
    whatever now sits in that place. If the id itself has been taken since the
    deletion, the row comes back under a new one. The column names come from
    the row, read from this same table, so nothing user-supplied reaches the SQL.
    """
    row = dict(row)
    if row.get("id") is not None and query(f"SELECT 1 FROM {table} WHERE id = ?", (row["id"],)):
        row.pop("id")
    columns = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    return execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(row.values()))


def _taken(table: str, name_column: str, name: str, own_id) -> dict | None:
    """A different row of this table already using that name, if there is one."""
    for row in query(f"SELECT id, {name_column} AS name FROM {table}"
                     f" WHERE {name_column} = ? COLLATE NOCASE", (name,)):
        if row["id"] != own_id:
            return row
    return None


def restore(token: str) -> str | None:
    """Restore something deleted. Returns what kind it was, or None.

    Raises RestoreConflict when the name is in use again.
    """
    rows = query("SELECT kind, payload FROM trash WHERE token = ?", (token,))
    if not rows:
        return None
    kind, data = rows[0]["kind"], json.loads(rows[0]["payload"])
    if kind == "word":
        row = data["row"]
        if clash := _taken("words", "term", row["term"], row.get("id")):
            raise RestoreConflict(
                f"“{clash['name']}” is in your vocabulary again, so the deleted card"
                " was left alone — delete the new one first if you want the old one back.")
        word_id = _reinsert("words", row)
        for collection_id in data.get("collections", []):
            if query("SELECT 1 FROM collections WHERE id = ?", (collection_id,)):
                execute("INSERT OR IGNORE INTO word_collections (word_id, collection_id)"
                        " VALUES (?,?)", (word_id, collection_id))
    elif kind == "material":
        _reinsert("materials", data["row"])
    elif kind == "category":
        row = data["row"]
        if clash := _taken("categories", "name", row["name"], row.get("id")):
            raise RestoreConflict(f"Category “{clash['name']}” exists again.")
        _reinsert("categories", row)
        for word_id in data.get("words", []):
            execute("UPDATE words SET category = ? WHERE id = ?", (row["name"], word_id))
    elif kind == "plan":
        for row in data.get("rows", []):
            _reinsert("agent_tasks", row)
    elif kind == "collection":
        row = data["row"]
        if clash := _taken("collections", "name", row["name"], row.get("id")):
            raise RestoreConflict(f"Collection “{clash['name']}” exists again.")
        collection_id = _reinsert("collections", row)
        for word_id in data.get("words", []):
            if query("SELECT 1 FROM words WHERE id = ?", (word_id,)):
                execute("INSERT OR IGNORE INTO word_collections (word_id, collection_id)"
                        " VALUES (?,?)", (word_id, collection_id))
    else:
        return None
    execute("DELETE FROM trash WHERE token = ?", (token,))
    return kind


def sweep_orphans() -> int:
    """Drop collection memberships whose word or collection is gone.

    They used to be left behind by a restore that overwrote a card, and a
    stray row makes a collection claim more words than it holds.
    """
    where = ("WHERE word_id NOT IN (SELECT id FROM words)"
             " OR collection_id NOT IN (SELECT id FROM collections)")
    found = query(f"SELECT COUNT(*) AS n FROM word_collections {where}")[0]["n"]
    if found:
        execute(f"DELETE FROM word_collections {where}")
    return found


# ---------- The assistant's plan and memory ----------

def plan_clear() -> None:
    """Drop the previous plan: one plan at a time, so Continue is unambiguous."""
    execute("DELETE FROM agent_tasks")


# ---------------------------------------------------------------- warm-up

def warmup_get(day: str) -> dict | None:
    """The sheet for that day, with whatever has been answered so far."""
    rows = query("SELECT * FROM warmups WHERE day = ?", (day,))
    if not rows:
        return None
    row = dict(rows[0])
    row["items"] = json.loads(row["items"] or "[]")
    row["answers"] = json.loads(row["answers"] or "{}")
    return row


def warmup_save(day: str, items: list[dict]) -> None:
    """Write the day's sheet, replacing one that was already there."""
    execute("INSERT INTO warmups (day, items, answers) VALUES (?,?,'{}')"
            " ON CONFLICT(day) DO UPDATE SET items = excluded.items, answers = '{}'",
            (day, json.dumps(items, ensure_ascii=False)))


def warmup_set_items(day: str, items: list[dict]) -> None:
    """Replace the exercises, keeping the answers — for repairing an old sheet."""
    execute("UPDATE warmups SET items = ? WHERE day = ?",
            (json.dumps(items, ensure_ascii=False), day))


def warmup_answer(day: str, item_id: str, typed: str, right: bool,
                  shown: bool = False) -> dict:
    """Record one answer and give back everything answered so far."""
    sheet = warmup_get(day)
    if not sheet:
        return {}
    answers = sheet["answers"]
    answers[item_id] = {"typed": typed, "right": bool(right), "shown": bool(shown)}
    execute("UPDATE warmups SET answers = ? WHERE day = ?",
            (json.dumps(answers, ensure_ascii=False), day))
    return answers


def warmup_recent_words(days: int = 14) -> set[int]:
    """Words drilled lately, so a sheet can prefer the ones that were not."""
    seen = set()
    for row in query("SELECT items FROM warmups ORDER BY day DESC LIMIT ?", (days,)):
        for item in json.loads(row["items"] or "[]"):
            if item.get("word_id"):
                seen.add(item["word_id"])
    return seen


def warmup_history(limit: int = 14) -> list[dict]:
    """How each of the last sheets went."""
    out = []
    for row in query("SELECT day, items, answers FROM warmups ORDER BY day DESC LIMIT ?", (limit,)):
        answers = json.loads(row["answers"] or "{}")
        out.append({"day": row["day"],
                    "total": len(json.loads(row["items"] or "[]")),
                    "answered": len(answers),
                    "right": sum(1 for a in answers.values() if a.get("right")),
                    "shown": sum(1 for a in answers.values() if a.get("shown"))})
    return out


def plan_drop() -> str | None:
    """Drop the plan by hand and return the key that brings it back.

    Clearing it in code is one thing; a person pressing a button is another, so
    this goes through the trash like every other deletion in the app.
    """
    rows = query("SELECT * FROM agent_tasks ORDER BY id")
    if not rows:
        return None
    token = _to_trash("plan", {"rows": rows})
    execute("DELETE FROM agent_tasks")
    return token


def plan_add(titles: list[str]) -> int:
    """Write the steps of a new plan and return how many were stored."""
    clean = [t.strip()[:300] for t in titles if t and t.strip()]
    for title in clean:
        execute("INSERT INTO agent_tasks (title) VALUES (?)", (title,))
    return len(clean)


def plan_list() -> list[dict]:
    return query("SELECT id, title, status, result FROM agent_tasks ORDER BY id")


def plan_next() -> dict | None:
    rows = query("SELECT id, title FROM agent_tasks WHERE status = 'pending' ORDER BY id LIMIT 1")
    return rows[0] if rows else None


def plan_close(task_id: int, status: str, result: str = "") -> bool:
    if status not in ("done", "failed"):
        return False
    if not query("SELECT 1 FROM agent_tasks WHERE id = ?", (task_id,)):
        return False
    execute("UPDATE agent_tasks SET status = ?, result = ? WHERE id = ?",
            (status, result.strip()[:500], task_id))
    return True


def plan_progress() -> dict:
    """Counts for the interface: what is left, what is done, what failed."""
    counts = {row["status"]: row["n"] for row in query(
        "SELECT status, COUNT(*) AS n FROM agent_tasks GROUP BY status")}
    return {"pending": counts.get("pending", 0), "done": counts.get("done", 0),
            "failed": counts.get("failed", 0),
            "total": sum(counts.values())}


def notes_list() -> list[dict]:
    """Standing rules the assistant keeps between sessions."""
    return query("SELECT id, note FROM agent_notes ORDER BY id")


def note_add(note: str) -> int | None:
    clean = note.strip()[:300]
    if not clean:
        return None
    if query("SELECT 1 FROM agent_notes WHERE note = ? COLLATE NOCASE", (clean,)):
        return None
    return execute("INSERT INTO agent_notes (note) VALUES (?)", (clean,))


def note_delete(note_id: int) -> bool:
    if not query("SELECT 1 FROM agent_notes WHERE id = ?", (note_id,)):
        return False
    execute("DELETE FROM agent_notes WHERE id = ?", (note_id,))
    return True


# ---------- Daily progress ----------

def log_activity(action: str, word_id: int | None = None) -> None:
    """Record a decision on a card: today's counts and the streak come from this."""
    execute("INSERT INTO activity (day, action, word_id) VALUES (?,?,?)",
            (date.today().isoformat(), action, word_id))


def activity_days(days: int = 56) -> list[dict]:
    """One row per day for the chart: what was done, oldest first. Days with
    nothing done are filled in, or the chart would lie about how steady it was."""
    rows = query("SELECT day, action, COUNT(*) AS n FROM activity"
                 " WHERE day >= ? GROUP BY day, action",
                 ((date.today() - timedelta(days=days - 1)).isoformat(),))
    counts: dict[str, dict[str, int]] = {}
    for row in rows:
        counts.setdefault(row["day"], {})[row["action"]] = row["n"]
    out = []
    for step in range(days - 1, -1, -1):
        day = (date.today() - timedelta(days=step)).isoformat()
        got = counts.get(day, {})
        out.append({"day": day, "learned": got.get("learned", 0),
                    "postponed": got.get("postponed", 0), "warmup": got.get("warmup", 0)})
    return out


def shape_of_vocabulary() -> dict:
    """The breakdowns the statistics page draws: by level, and by how finished
    the cards are. Both come from one pass so the numbers cannot disagree."""
    levels = {row["level"] or "—": row["n"] for row in
              query("SELECT level, COUNT(*) AS n FROM words GROUP BY level ORDER BY level")}
    parts = {row["part_of_speech"] or "—": row["n"] for row in
             query("SELECT part_of_speech, COUNT(*) AS n FROM words"
                   " GROUP BY part_of_speech ORDER BY n DESC LIMIT 12")}
    added = [{"day": row["day"], "n": row["n"]} for row in
             query("SELECT substr(created_at, 1, 7) AS day, COUNT(*) AS n FROM words"
                   " GROUP BY day ORDER BY day")]
    return {"levels": levels, "parts": parts, "added": added}


def today_progress() -> dict:
    """How many cards were done today, and how many days in a row you have studied."""
    today = date.today().isoformat()
    counts = {row["action"]: row["n"] for row in query(
        "SELECT action, COUNT(*) AS n FROM activity WHERE day = ? GROUP BY action", (today,))}
    learned, postponed = counts.get("learned", 0), counts.get("postponed", 0)
    warmup = counts.get("warmup", 0)      # exercises answered right on the day's sheet
    days = [row["day"] for row in query(
        "SELECT DISTINCT day FROM activity ORDER BY day DESC LIMIT 400")]
    streak, expected = 0, date.today()
    # There may be nothing today yet, so the streak is counted from yesterday
    if days and days[0] != today:
        expected = expected - timedelta(days=1)
    for day in days:
        if day > expected.isoformat():
            continue
        if day != expected.isoformat():
            break
        streak += 1
        expected -= timedelta(days=1)
    return {"learned": learned, "postponed": postponed, "warmup": warmup,
            "done": learned + postponed, "streak": streak}


def backup() -> Path | None:
    """A copy of the database for today: one file a day, the last KEEP_BACKUPS.
    Uses SQLite's own backup, which is safe even in the middle of a write."""
    if not DB.exists():
        return None
    BACKUPS.mkdir(parents=True, exist_ok=True)
    target = BACKUPS / f"{DB.stem}-{date.today().isoformat()}.db"
    if not target.exists():
        with closing(connect()) as source, closing(sqlite3.connect(target)) as copy:
            source.backup(copy)
    # Dated copies of this database only: not another one's, nor those made by hand
    for old in sorted(BACKUPS.glob(f"{DB.stem}-????-??-??.db"))[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return target


def export_all() -> dict:
    """The whole database for the export file: words, lessons, categories, collections."""
    return {
        "app": "english-coach",
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "categories": category_names(),
        "collections": query("SELECT id, name FROM collections ORDER BY name COLLATE NOCASE"),
        "words": list_words(),
        "materials": list_materials(),
    }


def import_all(data: dict) -> dict:
    """Read an export back in. Only adds — nothing here overwrites or deletes.

    A card that is already in the vocabulary is left exactly as it is, so a file
    from last month cannot undo this month's edits. The point is to get a
    vocabulary back onto a fresh machine, not to merge two of them.
    """
    if not isinstance(data, dict) or not isinstance(data.get("words"), list):
        raise ValueError("This is not an English Coach export file")

    counts = {"words": 0, "skipped": 0, "collections": 0, "categories": 0, "lessons": 0}

    known = {name.lower() for name in category_names()}
    for name in _list(data.get("categories")):
        if isinstance(name, str) and name.strip() and name.strip().lower() not in known:
            add_category(name.strip()[:40])
            known.add(name.strip().lower())
            counts["categories"] += 1

    # Collections are matched by name: the ids in the file mean nothing here
    by_name = {c["name"].lower(): c["id"] for c in list_collections()}
    file_ids: dict[int, int] = {}
    # A hand-edited file can hold anything; whatever is not the right shape is
    # passed over rather than allowed to stop the whole import.
    for entry in _list(data.get("collections")):
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()[:40]
        if not name:
            continue
        if name.lower() not in by_name:
            by_name[name.lower()] = add_collection(name)
            counts["collections"] += 1
        if isinstance(entry.get("id"), int):
            file_ids[entry["id"]] = by_name[name.lower()]

    for word in data["words"]:
        if not isinstance(word, dict) or not str(word.get("term") or "").strip():
            continue
        item = {
            "term": word["term"],
            "transcription": word.get("transcription", ""),
            "part_of_speech": word.get("part_of_speech", ""),
            "forms": word.get("forms", ""),
            # the export writes the stored names, which differ from the model's
            "translation_uk": word.get("translation", ""),
            "definition_en": word.get("definition", ""),
            "level": word.get("level", "B1"),
            "category": word.get("category", FALLBACK_CATEGORY),
            "examples": word.get("examples") or [],
            "family": word.get("family") or [],
            "synonyms": word.get("synonyms") or [],
        }
        word_id = add_word(item)
        if not word_id:
            counts["skipped"] += 1
            continue
        counts["words"] += 1
        if word.get("note"):
            execute("UPDATE words SET note = ? WHERE id = ?", (str(word["note"])[:2000], word_id))
        for key in ("learned", "favorite"):
            if word.get(key):
                execute(f"UPDATE words SET {key} = 1 WHERE id = ?", (word_id,))
        for old_id in _list(word.get("collections")):
            if isinstance(old_id, int) and (new_id := file_ids.get(old_id)):
                execute("INSERT OR IGNORE INTO word_collections (word_id, collection_id)"
                        " VALUES (?,?)", (word_id, new_id))

    titles = {m["title"].lower() for m in list_materials()}
    for material in _list(data.get("materials")):
        if not isinstance(material, dict):
            continue
        title = str(material.get("title") or "").strip()
        if not title or title.lower() in titles or not isinstance(material.get("lesson"), dict):
            continue
        add_material(title, material.get("source_type", "text"), material.get("source_text", ""),
                     material.get("file_name", ""), material["lesson"])
        titles.add(title.lower())
        counts["lessons"] += 1
    return counts


def _list(value) -> list:
    """A list from the import file, or an empty one if it is anything else."""
    return value if isinstance(value, list) else []


_shared = threading.local()     # the connection session() keeps for this thread


@contextmanager
def session():
    """Let every query() and execute() of this thread share one connection.

    Opening a database means reading its schema again, which takes far longer
    than most of the queries. One request makes a dozen of them, so it opens
    the file once — and only when it gets to the first query. Each execute()
    is still a transaction of its own.
    """
    if getattr(_shared, "on", False):
        yield                       # already inside one
        return
    _shared.on, _shared.conn, _shared.db = True, None, None
    try:
        yield
    finally:
        conn, _shared.on, _shared.conn = _shared.conn, False, None
        if conn is not None:
            conn.close()


@contextmanager
def _connection():
    """The session's connection, or one just for this call outside a session."""
    if not getattr(_shared, "on", False):
        with closing(connect()) as conn:
            yield conn
        return
    if _shared.conn is not None and _shared.db != DB:   # use() moved to another file
        _shared.conn.close()
        _shared.conn = None
    if _shared.conn is None:
        _shared.conn, _shared.db = connect(), DB
    yield _shared.conn


def query(sql: str, params: tuple = ()) -> list[dict]:
    with _connection() as conn:
        return [dict(row) for row in conn.execute(sql, params)]


def execute(sql: str, params: tuple = ()) -> int:
    with _connection() as conn, conn:
        return conn.execute(sql, params).lastrowid


# ---------- Materials ----------

def add_material(title, source_type, source_text, file_name, lesson: dict) -> int:
    return execute(
        "INSERT INTO materials (title, source_type, source_text, file_name, lesson) VALUES (?,?,?,?,?)",
        (title, source_type, source_text, file_name, json.dumps(lesson, ensure_ascii=False)),
    )


def _material(row: dict) -> dict:
    row["lesson"] = json.loads(row["lesson"])
    return row


def list_materials() -> list[dict]:
    return [_material(r) for r in query("SELECT * FROM materials ORDER BY id DESC")]


def get_material(material_id: int) -> dict | None:
    rows = query("SELECT * FROM materials WHERE id = ?", (material_id,))
    return _material(rows[0]) if rows else None


def set_material_notes(material_id: int, notes: str) -> bool:
    if not query("SELECT 1 FROM materials WHERE id = ?", (material_id,)):
        return False
    execute("UPDATE materials SET notes = ? WHERE id = ?", (notes, material_id))
    return True


# ---------- Categories ----------

def category_names() -> list[str]:
    return [row["name"] for row in
            query("SELECT name FROM categories ORDER BY position, name COLLATE NOCASE")]


def list_categories() -> list[dict]:
    return query(
        "SELECT c.id, c.name, COUNT(w.id) AS words FROM categories c"
        " LEFT JOIN words w ON w.category = c.name COLLATE NOCASE"
        " GROUP BY c.id, c.name ORDER BY c.position, c.name COLLATE NOCASE")


def add_category(name: str) -> int:
    position = query("SELECT COALESCE(MAX(position), 0) + 1 AS n FROM categories")[0]["n"]
    return execute("INSERT INTO categories (name, position) VALUES (?,?)", (name, position))


def rename_category(category_id: int, name: str) -> bool:
    rows = query("SELECT name FROM categories WHERE id = ?", (category_id,))
    if not rows:
        return False
    execute("UPDATE categories SET name = ? WHERE id = ?", (name, category_id))
    execute("UPDATE words SET category = ? WHERE category = ? COLLATE NOCASE", (name, rows[0]["name"]))
    return True


def delete_category(category_id: int) -> str | None:
    """Delete a category; its words move to the fallback one. Returns the undo
    key — restoring the category brings its words back with it."""
    rows = query("SELECT * FROM categories WHERE id = ?", (category_id,))
    if not rows or rows[0]["name"].lower() == FALLBACK_CATEGORY.lower():
        return None
    if not query("SELECT 1 FROM categories WHERE name = ? COLLATE NOCASE", (FALLBACK_CATEGORY,)):
        add_category(FALLBACK_CATEGORY)
    moved = [r["id"] for r in query("SELECT id FROM words WHERE category = ? COLLATE NOCASE",
                                    (rows[0]["name"],))]
    token = _to_trash("category", {"row": rows[0], "words": moved})
    execute("UPDATE words SET category = ? WHERE category = ? COLLATE NOCASE",
            (FALLBACK_CATEGORY, rows[0]["name"]))
    execute("DELETE FROM categories WHERE id = ?", (category_id,))
    return token


def delete_material(material_id: int) -> str | None:
    """Delete a lesson; words already added to the vocabulary stay."""
    rows = query("SELECT * FROM materials WHERE id = ?", (material_id,))
    if not rows:
        return None
    token = _to_trash("material", {"row": rows[0]})
    execute("DELETE FROM materials WHERE id = ?", (material_id,))
    return token


def set_material_level(material_id: int, level: str) -> bool:
    material = get_material(material_id)
    if not material:
        return False
    material["lesson"]["level"] = level
    execute("UPDATE materials SET lesson = ? WHERE id = ?",
            (json.dumps(material["lesson"], ensure_ascii=False), material_id))
    return True


# ---------- Vocabulary ----------

_ARTICLES = ("a ", "an ", "the ", "to ")


def normalize_term(term: str) -> str:
    """The duplicate-lookup key: no case, articles, hyphens or punctuation."""
    text = " ".join(str(term).lower().split())
    text = text.replace("\u2019", "'").replace("-", " ").strip(" .,!?;:\"'")
    for article in _ARTICLES:
        if text.startswith(article):
            text = text[len(article):]
            break
    return " ".join(text.split())


def find_word(term: str) -> dict | None:
    """Find a card for the same word even when the spelling differs a little.
    Looks it up by term_key, an indexed column, instead of scanning the table."""
    key = normalize_term(term)
    if not key:
        return None
    rows = query("SELECT * FROM words WHERE term_key = ?", (key,))
    if rows:
        return _word(rows[0])
    rows = query("SELECT * FROM words WHERE term = ? COLLATE NOCASE", (str(term).strip(),))
    return _word(rows[0]) if rows else None


def _word(row: dict) -> dict:
    row["examples"] = json.loads(row["examples"] or "[]")
    row["family"] = json.loads(row.get("family") or "[]")
    row["synonyms"] = json.loads(row.get("synonyms") or "[]")
    return row


FEW_WORDS = 500     # up to here memberships are looked up by word, not all read


def _with_collections(rows: list[dict]) -> list[dict]:
    """Add to every word the ids of the collections it belongs to."""
    members: dict[int, list[int]] = {}
    sql, ids = "SELECT word_id, collection_id FROM word_collections", ()
    if len(rows) <= FEW_WORDS:
        ids = tuple(row["id"] for row in rows)
        sql += f" WHERE word_id IN ({','.join('?' * len(ids))})"
    for row in query(sql, ids):
        members.setdefault(row["word_id"], []).append(row["collection_id"])
    for row in rows:
        row["collections"] = members.get(row["id"], [])
    return rows


def list_words() -> list[dict]:
    return _with_collections([_word(r) for r in query("SELECT * FROM words ORDER BY id DESC")])


def random_words(limit: int, complete_only: bool = False) -> list[dict]:
    """Some cards with a translation, drawn at random — enough to make a quiz
    from without reading the whole vocabulary."""
    where = "w.translation <> ''" + (f" AND {COMPLETE}" if complete_only else "")
    return [_word(r) for r in query(
        "SELECT * FROM words WHERE id IN (SELECT w.id FROM words w"
        f" WHERE {where} ORDER BY RANDOM() LIMIT ?)", (int(limit),))]


def delete_word(word_id: int) -> str | None:
    """Delete a card and return the key that brings it back."""
    rows = query("SELECT * FROM words WHERE id = ?", (word_id,))
    if not rows:
        return None
    collections = [r["collection_id"] for r in
                   query("SELECT collection_id FROM word_collections WHERE word_id = ?", (word_id,))]
    token = _to_trash("word", {"row": rows[0], "collections": collections})
    execute("DELETE FROM word_collections WHERE word_id = ?", (word_id,))
    execute("DELETE FROM words WHERE id = ?", (word_id,))
    return token


# ---------- Collections ----------

def list_collections() -> list[dict]:
    return query(
        "SELECT c.id, c.name, COUNT(wc.word_id) AS words FROM collections c"
        " LEFT JOIN word_collections wc ON wc.collection_id = c.id"
        " GROUP BY c.id, c.name ORDER BY c.name COLLATE NOCASE")


def add_collection(name: str) -> int:
    return execute("INSERT INTO collections (name) VALUES (?)", (name,))


def rename_collection(collection_id: int, name: str) -> bool:
    if not query("SELECT 1 FROM collections WHERE id = ?", (collection_id,)):
        return False
    execute("UPDATE collections SET name = ? WHERE id = ?", (name, collection_id))
    return True


def delete_collection(collection_id: int) -> str | None:
    rows = query("SELECT * FROM collections WHERE id = ?", (collection_id,))
    if not rows:
        return None
    members = [r["word_id"] for r in
               query("SELECT word_id FROM word_collections WHERE collection_id = ?", (collection_id,))]
    token = _to_trash("collection", {"row": rows[0], "words": members})
    execute("DELETE FROM word_collections WHERE collection_id = ?", (collection_id,))
    execute("DELETE FROM collections WHERE id = ?", (collection_id,))
    return token


def set_word_collection(word_id: int, collection_id: int, on: bool) -> bool:
    """Put a word into a collection or take it out."""
    if not query("SELECT 1 FROM words WHERE id = ?", (word_id,)):
        return False
    if not query("SELECT 1 FROM collections WHERE id = ?", (collection_id,)):
        return False
    if on:
        execute("INSERT OR IGNORE INTO word_collections (word_id, collection_id) VALUES (?,?)",
                (word_id, collection_id))
    else:
        execute("DELETE FROM word_collections WHERE word_id = ? AND collection_id = ?",
                (word_id, collection_id))
    return True


def _insert_word(sql: str, params: tuple) -> int | None:
    """Insert a card, or None if the same term got in first.

    The lookup before it and the insert are two steps, so phone and laptop
    adding one word at the same moment can both pass the lookup. The UNIQUE
    column catches the second; this turns that into "already there".
    """
    try:
        return execute(sql, params)
    except sqlite3.IntegrityError:
        return None


def add_word(item: dict, material_id: int | None = None) -> int | None:
    """Add a card; returns None if the word is already there."""
    term = (item.get("term") or "").strip()
    if not term or find_word(term):
        return None
    return _insert_word(
        "INSERT INTO words (term, term_key, transcription, part_of_speech, forms, translation,"
        " definition, level, category, examples, family, synonyms, material_id)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            term,
            normalize_term(term),
            item.get("transcription", ""),
            item.get("part_of_speech", ""),
            item.get("forms", ""),
            item.get("translation_uk", ""),
            item.get("definition_en", ""),
            item.get("level", "B1"),
            item.get("category", "Other"),
            json.dumps(item.get("examples", []), ensure_ascii=False),
            json.dumps(item.get("family", []), ensure_ascii=False),
            json.dumps(item.get("synonyms", []), ensure_ascii=False),
            material_id,
        ),
    )


def add_example(word_id: int, en: str, uk: str) -> list | None:
    """Add your own example to a card; returns the updated list."""
    rows = query("SELECT examples FROM words WHERE id = ?", (word_id,))
    if not rows:
        return None
    examples = json.loads(rows[0]["examples"] or "[]")
    examples.append({"en": en, "uk": uk, "tense": "", "form": "", "own": True})
    execute("UPDATE words SET examples = ? WHERE id = ?",
            (json.dumps(examples, ensure_ascii=False), word_id))
    return examples


def delete_example(word_id: int, index: int) -> list | None:
    rows = query("SELECT examples FROM words WHERE id = ?", (word_id,))
    if not rows:
        return None
    examples = json.loads(rows[0]["examples"] or "[]")
    if not 0 <= index < len(examples):
        return None
    examples.pop(index)
    execute("UPDATE words SET examples = ? WHERE id = ?",
            (json.dumps(examples, ensure_ascii=False), word_id))
    return examples


def rename_word(word_id: int, term: str) -> None:
    """Rename a card: the lookup key is updated along with the term."""
    execute("UPDATE words SET term = ?, term_key = ? WHERE id = ?",
            (term, normalize_term(term), word_id))


def complete_word(word_id: int, item: dict) -> bool:
    """Fill a card out with fresh data, keeping your own examples and translation."""
    rows = query("SELECT * FROM words WHERE id = ?", (word_id,))
    if not rows:
        return False
    current = _word(rows[0])
    mine = [e for e in current["examples"] if e.get("own")]
    examples = list(item.get("examples") or []) + mine
    execute(
        "UPDATE words SET transcription = ?, part_of_speech = ?, forms = ?, translation = ?,"
        " definition = ?, examples = ?, family = ?, synonyms = ? WHERE id = ?",
        (item.get("transcription", ""), item.get("part_of_speech", ""), item.get("forms", ""),
         current["translation"] or item.get("translation_uk", ""),
         item.get("definition_en", ""),
         json.dumps(examples, ensure_ascii=False),
         json.dumps(item.get("family", []), ensure_ascii=False),
         json.dumps(item.get("synonyms", []), ensure_ascii=False), word_id))
    return True


def set_related(word_id: int, family: list, synonyms: list) -> bool:
    """Update only the related words and synonyms; the rest of the card is untouched."""
    if not query("SELECT 1 FROM words WHERE id = ?", (word_id,)):
        return False
    execute("UPDATE words SET family = ?, synonyms = ? WHERE id = ?",
            (json.dumps(family, ensure_ascii=False), json.dumps(synonyms, ensure_ascii=False), word_id))
    return True


# A card with no examples is a stub: the word and its translation, nothing to
# study from. Half a vocabulary can look like this after importing lists.
COMPLETE = "w.examples NOT IN ('[]', '')"


def due_words(collection_id: int | None = None, limit: int | None = None,
              complete_only: bool = False) -> list[dict]:
    """Words due today, in the order a session should go through them.

    Learned ones are left out. Cards that have already been round the ladder
    come first — they came back for a reason — and new ones follow. With a
    limit this is one evening's deck rather than everything at once: a queue of
    a thousand cards is not a queue, it is a wall.
    """
    where = ["w.learned = 0", "w.due <= ?"]
    params: list = [date.today().isoformat()]
    source = "words w"
    if collection_id:
        source = "words w JOIN word_collections wc ON wc.word_id = w.id"
        where.append("wc.collection_id = ?")
        params.append(collection_id)
    if complete_only:
        where.append(COMPLETE)
    sql = (f"SELECT w.* FROM {source} WHERE " + " AND ".join(where)
           + " ORDER BY (w.reps = 0), w.due, w.id")
    if limit:
        sql += " LIMIT ?"
        params.append(int(limit))
    return _with_collections([_word(r) for r in query(sql, tuple(params))])


def incomplete_count() -> int:
    """How many cards are still only a word and a translation."""
    return query(f"SELECT COUNT(*) AS n FROM words w WHERE NOT {COMPLETE}")[0]["n"]


def next_incomplete(skip: set[int] | None = None) -> dict | None:
    """The next stub to fill out, newest first — those are the ones you just added."""
    rows = query(f"SELECT id, term FROM words w WHERE NOT {COMPLETE} ORDER BY id DESC LIMIT 200")
    for row in rows:
        if not skip or row["id"] not in skip:
            return row
    return None


def due_count() -> int:
    """How many cards are due today, without building the deck to count them."""
    return query("SELECT COUNT(*) AS n FROM words WHERE learned = 0 AND due <= ?",
                 (date.today().isoformat(),))[0]["n"]


def study_words(limit: int | None = None, complete_only: bool = False) -> list[dict]:
    """Every card still in study, whatever its due date — for when you want to
    go through all of them, not only what is scheduled for today."""
    sql = "SELECT w.* FROM words w WHERE w.learned = 0"
    if complete_only:
        sql += f" AND {COMPLETE}"
    sql += " ORDER BY w.term_key"
    params: tuple = ()
    if limit:
        sql += " LIMIT ?"
        params = (int(limit),)
    return _with_collections([_word(r) for r in query(sql, params)])


def get_word(word_id: int) -> dict | None:
    rows = query("SELECT * FROM words WHERE id = ?", (word_id,))
    return _with_collections([_word(rows[0])])[0] if rows else None


def favorite_words() -> list[dict]:
    """Favourite cards. The due date is ignored: this is a deck you open when
    you feel like it, not a queue for today."""
    rows = query("SELECT * FROM words WHERE favorite = 1 AND learned = 0"
                 " ORDER BY term_key")
    return _with_collections([_word(r) for r in rows])


def learned_words() -> list[dict]:
    """Learned words — to look through and bring back into reviews if needed."""
    rows = query("SELECT * FROM words WHERE learned = 1 ORDER BY term_key")
    return _with_collections([_word(r) for r in rows])


def set_favorite(word_id: int, favorite: bool) -> bool:
    if not query("SELECT 1 FROM words WHERE id = ?", (word_id,)):
        return False
    execute("UPDATE words SET favorite = ? WHERE id = ?", (1 if favorite else 0, word_id))
    return True


def set_learned(word_id: int, learned: bool) -> bool:
    """Mark a word as learned, or put it back into study."""
    if not query("SELECT 1 FROM words WHERE id = ?", (word_id,)):
        return False
    if learned:
        execute("UPDATE words SET learned = 1 WHERE id = ?", (word_id,))
    else:
        # Start over: the word shows up in today's reviews again
        execute("UPDATE words SET learned = 0, reps = 0, interval_days = 0, ease = 2.5, due = ?"
                " WHERE id = ?", (date.today().isoformat(), word_id))
    return True


# The pauses between reviews. Nothing is postponed on its own: a card moves
# along this ladder only when the person presses Later.
POSTPONE_LADDER = (1, 3, 7, 14, 30, 60)


def postpone_word(word_id: int) -> dict | None:
    """Put a card off for a few days. Each further postponement is a longer
    pause, so a word you know well gradually stops coming up."""
    rows = query("SELECT reps FROM words WHERE id = ?", (word_id,))
    if not rows:
        return None
    step = min(int(rows[0]["reps"] or 0), len(POSTPONE_LADDER) - 1)
    days = POSTPONE_LADDER[step]
    due = (date.today() + timedelta(days=days)).isoformat()
    execute("UPDATE words SET reps = reps + 1, interval_days = ?, due = ? WHERE id = ?",
            (days, due, word_id))
    return {"days": days, "due": due}


def resume_word(word_id: int) -> bool:
    """Bring a postponed card back into today's queue and reset the ladder."""
    if not query("SELECT 1 FROM words WHERE id = ?", (word_id,)):
        return False
    execute("UPDATE words SET reps = 0, interval_days = 0, due = ? WHERE id = ?",
            (date.today().isoformat(), word_id))
    return True


def resume_all() -> int:
    """Bring every postponed card back — for when you want to start over."""
    today = date.today().isoformat()
    rows = query("SELECT COUNT(*) AS n FROM words WHERE learned = 0 AND due > ?", (today,))
    execute("UPDATE words SET reps = 0, interval_days = 0, due = ? WHERE learned = 0 AND due > ?",
            (today, today))
    return rows[0]["n"]
