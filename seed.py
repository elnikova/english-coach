"""Fill the database with the learning material from seed_data.json.

    python seed.py                 the app's database (COACH_DB, or data/coach.db)
    python seed.py --db PATH       another one; it is created if it is not there

It can be run again at any time. What it has applied is written down in the
table seed_applied, one row a record, and that decides what happens next:

  a new record       is added, once;
  a changed record   is updated, but only if the row is still as seed.py left it;
  a deleted row      stays deleted, whatever the file says;
  a row that was in the database before seed.py is taken as applied: it is not
  added twice, and if it differs from the file it is hers and is left alone.

A record gone from the file changes nothing in the database. Everything is one
transaction: either the whole file is in, or none of it. A database that already
exists is copied to backups/ first.
"""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()               # COACH_DB may be set there, and the app reads it too
except ImportError:
    pass

from coach import db  # noqa: E402
from coach.book import NO_UNIT, STORED  # noqa: E402

DATA_FILE = Path(__file__).resolve().parent / "seed_data.json"
ITEM_LENGTH = 40        # book.save_answer keeps this much of an exercise's name
SHOWN = 10              # how many names to print before "and N more"


class SeedError(Exception):
    """Something the person can put right. Printed as it is, with no traceback."""


# ---------- What the file holds ----------

class Section:
    """One list of the file and the table it goes into.

    fields maps a field of the record to its default; REQUIRED has none. The
    type of the default is the type the field must have.
    """
    REQUIRED = object()
    positioned = False      # new rows go to the end of the list they belong to

    def __init__(self, name: str, table: str, fields: dict, columns: dict | None = None,
                 title: str = "key", unique: tuple = ()):
        self.name, self.table, self.fields, self.title = name, table, fields, title
        self.columns = {field: field for field in fields} | (columns or {})
        self.unique = unique            # fields that name the same thing in the database

    # -- the record, checked and with its defaults filled in

    def clean(self, record: dict) -> dict:
        where = f"{self.name}: “{record.get('key', '?')}”"
        if unknown := set(record) - set(self.fields) - {"key"}:
            raise SeedError(f"{where} has a field nobody reads: {', '.join(sorted(unknown))}")
        item = {}
        for field, default in self.fields.items():
            value = record.get(field, default)
            if value is self.REQUIRED or (default is self.REQUIRED and value in ("", None)):
                raise SeedError(f"{where} has no {field}")
            wanted = str if default is self.REQUIRED else type(default)
            if field == "answer":
                pass                    # text or a list, by kind: Exercises.clean checks it
            elif not isinstance(value, wanted) or isinstance(value, bool):
                raise SeedError(f"{where}: {field} must be {_TYPES[wanted]}")
            item[field] = value
        return item

    # -- the record as a row, and the row as a record

    def to_row(self, item: dict, links: "Links") -> dict:
        return {self.columns[field]: _json(value) if isinstance(value, (list, dict)) else value
                for field, value in item.items()}

    def from_row(self, row: dict, links: "Links") -> dict:
        item = {}
        for field, default in self.fields.items():
            value = row[self.columns[field]]
            if isinstance(default, (list, dict)):
                value = json.loads(value or _json(default))
            item[field] = "" if value is None else value
        return item

    # -- finding a row that was there before seed.py

    def names(self, key: str, item: dict) -> list[tuple]:
        return [(field, str(item[field]).strip().lower()) for field in self.unique]

    def names_of_row(self, row: dict) -> list[tuple]:
        return [(field, str(row[self.columns[field]]).strip().lower()) for field in self.unique]

    def on_insert(self, conn, key: str, row: dict) -> dict:
        """What a new row needs besides the record's own fields."""
        if self.positioned:
            row = row | {"position": _next(conn, self.table)}
        return row

    def on_update(self, conn, before: dict, row: dict) -> None:
        """What else has to follow when a row changes."""


class Categories(Section):
    positioned = True

    def on_update(self, conn, before, row):
        # A card holds the name of its category, not a number
        conn.execute("UPDATE words SET category = ? WHERE category = ? COLLATE NOCASE",
                     (row["name"], before["name"]))


class Keyed(Section):
    """A table with the record's key in it, so nothing else is needed to find it."""
    positioned = True

    def names(self, key, item):
        return [("key", key)]

    def names_of_row(self, row):
        return [("key", row["key"])]

    def on_insert(self, conn, key, row):
        return super().on_insert(conn, key, row) | {"key": key}


class Words(Section):
    def names(self, key, item):
        return [("term_key", db.normalize_term(item["term"])), ("term", item["term"].strip().lower())]

    def names_of_row(self, row):
        return [("term_key", row["term_key"] or db.normalize_term(row["term"])),
                ("term", row["term"].strip().lower())]

    def to_row(self, item, links):
        row = super().to_row(item, links)
        row["category"] = links.category_name(item["category"])
        row["material_id"] = links.row_id("lessons", item["lesson"])
        row["term_key"] = db.normalize_term(item["term"])
        return row

    def from_row(self, row, links):
        item = super().from_row(row, links)
        item["category"] = links.category_key(row["category"])
        item["lesson"] = links.key("lessons", row["material_id"])
        return item


class Exercises(Section):
    """The key is the name the answer is kept under in book_answers, so it is
    written into the row once and an update never touches it."""

    def clean(self, record):
        item = super().clean(record)
        where = f"{self.name}: “{record['key']}”"
        if len(record["key"]) > ITEM_LENGTH:
            raise SeedError(f"{where}: the key is longer than {ITEM_LENGTH} characters")
        if item["kind"] not in STORED:
            raise SeedError(f"{where}: kind must be one of {', '.join(STORED)}")
        if (item["unit"] == NO_UNIT) != (item["kind"] == "domake"):
            raise SeedError(f"{where}: only do/make has unit {NO_UNIT}, the others need their own")
        answers = item["answer"] if item["kind"] == "pick2" else [item["answer"]]
        if not isinstance(answers, list) or not all(isinstance(a, str) and a for a in answers):
            raise SeedError(f"{where}: the answer must be "
                            + ("a list of two words" if item["kind"] == "pick2" else "text"))
        if item["kind"] == "pick2" and len(answers) != 2:
            raise SeedError(f"{where}: the answer must be a list of two words")
        if item["kind"] == "puzzle":
            if "**" not in item["prompt"]:
                raise SeedError(f"{where}: the part to replace must be in **stars**")
        elif missing := [a for a in answers if a not in item["options"]]:
            raise SeedError(f"{where}: the answer is not among the options: {', '.join(missing)}")
        return item

    def names(self, key, item):
        return [("item", key)]

    def names_of_row(self, row):
        return [("item", row["item"])]

    def from_row(self, row, links):
        item = super().from_row(row, links)
        if row["kind"] == "pick2":
            item["answer"] = json.loads(row["answer"])
        return item

    def on_insert(self, conn, key, row):
        place = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM book_exercises"
                             " WHERE unit = ? AND kind = ?", (row["unit"], row["kind"])).fetchone()[0]
        return row | {"item": key, "position": place}


class WordCollections(Section):
    """Which word is in which collection. The key says both, so a link never
    changes: another word or another collection is another record."""

    def clean(self, record):
        item = super().clean(record)
        if record["key"] != f"{item['word']}|{item['collection']}":
            raise SeedError(f"{self.name}: the key “{record['key']}” must be"
                            f" “{item['word']}|{item['collection']}”")
        return item


NEEDED = Section.REQUIRED
LINKS = "word_collections"      # its rows have no id, so it is applied by a function of its own

# In this order, because a word needs its category and its lesson to be there
SECTIONS = [
    Categories("categories", "categories", {"name": NEEDED}, title="name", unique=("name",)),
    Section("collections", "collections", {"name": NEEDED}, title="name", unique=("name",)),
    Section("lessons", "materials",
            {"title": NEEDED, "source_type": "text", "file_name": "", "lesson": {}},
            title="title", unique=("title",)),
    Words("words", "words",
          {"term": NEEDED, "transcription": "", "part_of_speech": "", "forms": "",
           "translation": "", "definition": "", "level": "B1", "category": "", "lesson": "",
           "examples": [], "family": [], "synonyms": []},
          columns={"lesson": "material_id"}, title="term", unique=("term",)),
    WordCollections(LINKS, LINKS, {"word": NEEDED, "collection": NEEDED}),
    Section("book_words", "book_words", {"term": NEEDED, "unit": 0}, title="term", unique=("term",)),
    Exercises("exercises", "book_exercises",
              {"unit": 0, "kind": NEEDED, "prompt": "", "options": [], "answer": "", "note": ""}),
    Keyed("verb_groups", "verb_groups", {"title": NEEDED, "note": ""}, title="title"),
    Keyed("verbs", "irregular_verbs",
          {"group": NEEDED, "base": NEEDED, "past": NEEDED, "participle": NEEDED,
           "translation": NEEDED, "note": ""},
          columns={"group": "group_key"}, title="base"),
    Keyed("tip_topics", "tip_topics", {"title": NEEDED, "note": ""}, title="title"),
    Keyed("tips", "tips", {"topic": NEEDED, "title": NEEDED, "text": "", "examples": []},
          columns={"topic": "topic_key"}, title="title"),
]

# A field that names a record of another section
REFERENCES = [("words", "category", "categories"), ("words", "lesson", "lessons"),
              (LINKS, "word", "words"), (LINKS, "collection", "collections"),
              ("verbs", "group", "verb_groups"), ("tips", "topic", "tip_topics")]

_TYPES = {str: "text", int: "a whole number", list: "a list", dict: "an object"}


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _hash(item: dict) -> str:
    return hashlib.sha256(json.dumps(item, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _next(conn, table: str) -> int:
    return conn.execute(f"SELECT COALESCE(MAX(position), -1) + 1 FROM {table}").fetchone()[0]


def load(path: Path) -> dict:
    """Read the file and check all of it, before the database is touched.
    Gives back {section: {key: record}}."""
    if not path.exists():
        raise SeedError(
            f"There is no {path.name}: {path}\n"
            "It holds the learning material and is not kept in git. Copy it there from\n"
            "the computer that has it and run this again. The database was not touched.")
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as error:
        raise SeedError(f"Could not read {path}: {error}") from None
    except json.JSONDecodeError as error:
        raise SeedError(f"{path.name} is not valid JSON: line {error.lineno},"
                        f" column {error.colno}: {error.msg}") from None
    if not isinstance(raw, dict):
        raise SeedError(f"{path.name} must be an object with the sections in it")
    names = [section.name for section in SECTIONS]
    if unknown := set(raw) - set(names):
        raise SeedError(f"{path.name} has a section nobody reads: {', '.join(sorted(unknown))}."
                        f"\nThe sections are: {', '.join(names)}")

    data = {}
    for section in SECTIONS:
        records = raw.get(section.name, [])
        if not isinstance(records, list):
            raise SeedError(f"{section.name} must be a list")
        clean, taken = {}, {}
        for number, record in enumerate(records, 1):
            key = record.get("key") if isinstance(record, dict) else None
            if not isinstance(key, str) or not key.strip():
                raise SeedError(f"{section.name}: record {number} has no key")
            if key in clean:
                raise SeedError(f"{section.name}: the key “{key}” is there twice")
            item = section.clean(record)
            for name in section.names(key, item):
                if name in taken:
                    raise SeedError(f"{section.name}: “{taken[name]}” and “{key}” are the same"
                                    f" {section.title}")
                taken[name] = key
            clean[key] = item
        data[section.name] = clean
    for name, field, target in REFERENCES:
        for key, item in data[name].items():
            if item[field] and item[field] not in data[target]:
                raise SeedError(f"{name}: “{key}” points at {field} “{item[field]}”,"
                                f" which is not in {target}")
    return data


# ---------- Putting it into the database ----------

class Links:
    """Which row a record became, both ways round."""

    def __init__(self, conn):
        self.conn = conn
        self.applied = {(row["section"], row["key"]): dict(row)
                        for row in conn.execute("SELECT * FROM seed_applied")}
        self.keys = {(section, entry["row_id"]): key
                     for (section, key), entry in self.applied.items()}
        self._names = self._keys = None

    def row_id(self, section: str, key: str) -> int | None:
        entry = self.applied.get((section, key))
        return entry["row_id"] if entry else None

    def key(self, section: str, row_id: int | None) -> str:
        return self.keys.get((section, row_id), "") if row_id else ""

    def _categories(self):
        if self._names is None:
            self._names, self._keys = {}, {}
            for row in self.conn.execute("SELECT id, name FROM categories"):
                key = self.keys.get(("categories", row["id"]), "?" + row["name"].lower())
                self._names[key], self._keys[row["name"].lower()] = row["name"], key
        return self._names, self._keys

    def category_name(self, key: str) -> str:
        """The name the category goes by now. One she has deleted gives way to
        the category its cards were moved to."""
        return self._categories()[0].get(key, db.FALLBACK_CATEGORY)

    def category_key(self, name: str) -> str:
        return self._categories()[1].get((name or "").lower(), "?" + (name or "").lower())

    def record(self, section: str, key: str, row_id: int | None, source: str, stored: str) -> None:
        self.conn.execute(
            "INSERT INTO seed_applied (section, key, row_id, source, stored) VALUES (?,?,?,?,?)"
            " ON CONFLICT (section, key) DO UPDATE SET row_id = excluded.row_id,"
            " source = excluded.source, stored = excluded.stored, at = datetime('now', 'localtime')",
            (section, key, row_id, source, stored))
        self.applied[section, key] = {"row_id": row_id, "source": source, "stored": stored}
        self.keys[section, row_id] = key
        if section == "categories":
            self._names = self._keys = None


OUTCOMES = ("added", "updated", "present", "kept", "clash", "deleted")


def apply(conn: sqlite3.Connection, data: dict) -> dict:
    """Bring the database up to the file. The caller holds the transaction.
    Gives back {section: {outcome: [names]}}."""
    links = Links(conn)
    report = {}
    for section in SECTIONS:
        run = _apply_links if section.name == LINKS else _apply_section
        report[section.name] = run(conn, section, data[section.name], links)
    return report


def _apply_section(conn, section: Section, records: dict, links: Links) -> dict:
    """Changes first, new records after them: a record renamed in the file gives
    up its old name, and a new one may be there to take it."""
    done = {outcome: [] for outcome in OUTCOMES}
    known = {key for key in records if (section.name, key) in links.applied}
    _apply_changes(conn, section, {k: r for k, r in records.items() if k in known}, links, done)
    _apply_new(conn, section, {k: r for k, r in records.items() if k not in known}, links, done,
               owned={links.row_id(section.name, key) for key in known})
    return done


def _rows(conn, section: Section) -> dict:
    return {row["id"]: dict(row) for row in conn.execute(f"SELECT * FROM {section.table}")}


def _apply_changes(conn, section: Section, records: dict, links: Links, done: dict) -> None:
    """Records applied before: updated if the file has changed and the row has not."""
    rows = _rows(conn, section)
    for key, item in records.items():
        title, source = item.get(section.title, key), _hash(item)
        entry = links.applied[section.name, key]
        row = rows.get(entry["row_id"])
        if row is None:
            done["deleted"].append(title)
        elif entry["source"] != source:
            current = _hash(section.from_row(row, links))
            if current == source:           # the same change was made by hand already
                links.record(section.name, key, row["id"], source, source)
            elif current == entry["stored"] and _update(conn, section, row, item, links):
                links.record(section.name, key, row["id"], source,
                             _stored(conn, section, row["id"], links))
                done["updated"].append(title)
            else:
                done["kept"].append(title)


def _apply_new(conn, section: Section, records: dict, links: Links, done: dict, owned: set) -> None:
    """Records seen for the first time: added, or matched with a row that was here
    before. owned are the rows other records of the file already stand for."""
    rows = _rows(conn, section)
    by_name = {name: row_id for row_id, row in rows.items() for name in section.names_of_row(row)}
    for key, item in records.items():
        title, source = item.get(section.title, key), _hash(item)
        found = next((by_name[name] for name in section.names(key, item) if name in by_name), None)
        if found in owned:
            # Not written down as applied, so it is added when the name is free
            done["clash"].append(title)
        elif found is not None:
            # It was here before seed.py. The same as the file: from now on the
            # file may update it. Different: she has made it hers.
            same = _hash(section.from_row(rows[found], links)) == source
            links.record(section.name, key, found, source, source if same else "")
            owned.add(found)
            done["present"].append(title)
        else:
            row = section.on_insert(conn, key, section.to_row(item, links))
            row_id = conn.execute(
                f"INSERT INTO {section.table} ({', '.join(row)})"
                f" VALUES ({', '.join('?' for _ in row)})", tuple(row.values())).lastrowid
            links.record(section.name, key, row_id, source, _stored(conn, section, row_id, links))
            done["added"].append(title)


def _stored(conn, section: Section, row_id: int, links: Links) -> str:
    """The row as it now is. Not always the record: a card whose category was
    deleted goes to another one, and that must not look like an edit later."""
    row = conn.execute(f"SELECT * FROM {section.table} WHERE id = ?", (row_id,)).fetchone()
    return _hash(section.from_row(dict(row), links))


def _update(conn, section: Section, before: dict, item: dict, links: Links) -> bool:
    """Write the changed record over its row. False when the new name is taken by
    another row: that one is hers, so neither of the two is touched."""
    row = section.to_row(item, links)
    conn.execute("SAVEPOINT one_row")
    try:
        conn.execute(f"UPDATE {section.table} SET {', '.join(f'{c} = ?' for c in row)} WHERE id = ?",
                     (*row.values(), before["id"]))
        section.on_update(conn, before, row)
    except sqlite3.IntegrityError:
        conn.execute("ROLLBACK TO one_row")
        return False
    finally:
        conn.execute("RELEASE one_row")
    return True


def _apply_links(conn, section: Section, records: dict, links: Links) -> dict:
    """Words in collections. There is nothing in a link to change: it is there,
    or she has taken the word out of the collection."""
    done = {outcome: [] for outcome in OUTCOMES}
    words = {row["id"] for row in conn.execute("SELECT id FROM words")}
    collections = {row["id"] for row in conn.execute("SELECT id FROM collections")}
    present = {(row["word_id"], row["collection_id"])
               for row in conn.execute("SELECT word_id, collection_id FROM word_collections")}
    for key, item in records.items():
        pair = (links.row_id("words", item["word"]), links.row_id("collections", item["collection"]))
        source = _hash(item)
        entry = links.applied.get((section.name, key))
        if entry is not None and entry["source"] == source:
            if pair not in present:
                done["deleted"].append(key)
            continue
        if pair in present:
            done["present"].append(key)
        elif pair[0] in words and pair[1] in collections:
            conn.execute("INSERT INTO word_collections (word_id, collection_id) VALUES (?,?)", pair)
            present.add(pair)
            done["added"].append(key)
        else:
            # The word or the collection has been deleted. Not written down as
            # applied, so the link is made if she ever brings it back.
            done["deleted"].append(key)
            continue
        links.record(section.name, key, None, source, source)
    return done


# ---------- The run itself ----------

def _copy(path: Path) -> Path:
    """A copy of the database as it is before anything is written."""
    db.BACKUPS.mkdir(parents=True, exist_ok=True)
    stamp = f"{path.stem}-before-seed-{datetime.now():%Y%m%d-%H%M%S}"
    target, number = db.BACKUPS / f"{stamp}.db", 1
    while target.exists():
        number += 1
        target = db.BACKUPS / f"{stamp}-{number}.db"
    with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(target)) as copy:
        source.backup(copy)
    return target


def seed(data: dict, path: str | Path) -> tuple[dict, Path | None]:
    """Apply checked data to the database at this path. Gives back the report and
    the copy made before writing, or None when there was nothing to copy or
    nothing was written after all."""
    db.use(path)
    path = db.DB
    if path.is_dir():
        raise SeedError(f"{path} is a folder, not a database file")
    if not path.exists() or not path.stat().st_size:
        db.init()
        return _transaction(data), None

    with closing(sqlite3.connect(path)) as watch:
        tables = {name for name, in watch.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if tables and "words" not in tables:
            raise SeedError(f"{path} is a database of something else, so it was left alone")
        # data_version moves when another connection writes, which tells a run that
        # changed nothing from one that did
        version = watch.execute("PRAGMA data_version").fetchone()
        copy = _copy(path)
        db.init()
        report = _transaction(data)
        if watch.execute("PRAGMA data_version").fetchone() == version:
            copy.unlink()
            copy = None
    return report, copy


def _transaction(data: dict) -> dict:
    with closing(db.connect()) as conn:
        conn.isolation_level = None         # BEGIN and COMMIT are said here, not guessed
        conn.execute("BEGIN IMMEDIATE")
        try:
            report = apply(conn, data)
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    return report


def summary(report: dict) -> str:
    lines = []
    for outcome, heading in (("added", "Added"), ("updated", "Updated"),
                             ("kept", "Changed in the file, but edited here — left as it is"),
                             ("clash", "Not added, another record still has the name")):
        found = {name: done[outcome] for name, done in report.items() if done[outcome]}
        if not found and outcome in ("kept", "clash"):
            continue
        lines.append(f"{heading}: {sum(map(len, found.values()))}")
        for name, titles in found.items():
            more = f" … and {len(titles) - SHOWN} more" if len(titles) > SHOWN else ""
            lines.append(f"  {name} ({len(titles)}): {', '.join(titles[:SHOWN])}{more}")
    for outcome, heading in (("present", "Already here, taken as applied"),
                             ("deleted", "Deleted here, not brought back")):
        if count := sum(len(done[outcome]) for done in report.values()):
            lines.append(f"{heading}: {count}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fill the database with the learning material.")
    parser.add_argument("--db", metavar="PATH", help="the database file; without it the app's own:"
                        " COACH_DB, or data/coach.db")
    parser.add_argument("--data", metavar="PATH", type=Path, default=DATA_FILE,
                        help="the file with the material (seed_data.json)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):      # an old Windows console has no ə or ʃ
        sys.stdout.reconfigure(errors="replace")
    try:
        data = load(args.data)
        path = args.db or os.getenv("COACH_DB", "").strip() or db.DEFAULT_DB
        report, copy = seed(data, path)
    except SeedError as error:
        print(error)
        return 1
    except (sqlite3.Error, OSError) as error:
        print(f"Could not write to the database {db.DB}: {error}\n"
              "None of the material was added. If the app is busy, try again in a moment.")
        return 1
    print(f"Database: {db.DB}")
    if copy:
        print(f"Copy made before writing: {copy}")
    print(summary(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
