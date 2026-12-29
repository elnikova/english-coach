"""Checks the database and the API with no model requests. Run: python tests.py

It works on its own temporary database and never touches yours. Nothing to
install — the standard library is enough.
"""

import gzip
import http.client
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SANDBOX = Path(tempfile.mkdtemp(prefix="coach-tests-"))

# Swap the data folder before the database is touched, so the tests never see
# the real words and cannot damage them.
sys.path.insert(0, str(ROOT))
import seed  # noqa: E402
from coach import db  # noqa: E402

db.use(SANDBOX / "coach.db")

passed, failed = 0, 0


def check(name: str, condition, detail: str = "") -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  ok   {name}")
    else:
        failed += 1
        print(f"  FAIL {name}" + (f" — {detail}" if detail else ""))


def card(term: str, **extra) -> dict:
    item = {"term": term, "transcription": "/x/", "part_of_speech": "verb", "forms": "",
            "translation_uk": "translation", "definition_en": "definition", "level": "B1",
            "category": "Other", "examples": [{"en": f"I {term} it.", "uk": "I do it.",
                                               "tense": "Present Simple", "form": term}],
            "family": [], "synonyms": []}
    item.update(extra)
    return item


# ---------- Learning material ----------

def material() -> dict:
    """A small seed_data.json of our own. The real one is not in git, so the
    tests must not need it."""
    lesson = {"title": "Phrases", "level": "B1", "items": []}
    choose = [{"key": f"x1-choose-{n}", "unit": 1, "kind": "choose", "prompt": f"Question {n}",
               "options": ["yes", "no"], "answer": "yes"} for n in range(1, 26)]
    puzzle = [{"key": f"x2-puzzle-{n}", "unit": 2, "kind": "puzzle",
               "prompt": f"It is **very big** number {n}.", "answer": "huge"} for n in (1, 2, 3)]
    pairs = [("make", "money", "заробляти"), ("do", "the dishes", "мити посуд"),
             ("make", "the bed", "застелити ліжко"), ("do", "your best", "старатися"),
             ("make", "a mess", "насмітити")]
    domake = [{"key": f"x0-domake-{phrase}", "unit": 0, "kind": "domake", "prompt": f"____ {phrase}",
               "options": ["do", "make"], "answer": verb, "note": uk} for verb, phrase, uk in pairs]
    return {
        "categories": [{"key": "other", "name": "Other"}, {"key": "garden", "name": "Garden"}],
        "collections": [{"key": "trees", "name": "Trees"}],
        "lessons": [{"key": "phrases", "title": "Phrases", "lesson": lesson}],
        "words": [
            {"key": "seedling", "term": "a seedling", "translation": "саджанець",
             "category": "garden", "lesson": "phrases",
             "examples": [{"en": "The seedling grew.", "uk": "Саджанець виріс."}]},
            {"key": "orchard", "term": "orchard", "translation": "сад", "category": "garden"}],
        "word_collections": [
            {"key": "seedling|trees", "word": "seedling", "collection": "trees"},
            {"key": "orchard|trees", "word": "orchard", "collection": "trees"}],
        "book_words": [{"key": "appletree", "term": "appletree", "unit": 1},
                       {"key": "appleseed", "term": "appleseed", "unit": 2}],
        "exercises": choose + puzzle + domake + [
            {"key": "x1-pick2-1", "unit": 1, "kind": "pick2", "prompt": "Which two are opposites?",
             "options": ["hot", "cold", "red", "tall"], "answer": ["hot", "cold"]}],
        "verb_groups": [{"key": "same", "title": "Nothing changes", "note": "Не змінюється"},
                        {"key": "ends", "title": "All different"}],
        "verbs": [
            {"key": "broadcast", "group": "same", "base": "broadcast", "past": "broadcast",
             "participle": "broadcast", "translation": "транслювати"},
            {"key": "hang", "group": "ends", "base": "hang", "past": "hung",
             "participle": "hung", "translation": "вішати", "note": "hanged: про страту"},
            {"key": "forgive", "group": "ends", "base": "forgive", "past": "forgave",
             "participle": "forgiven", "translation": "пробачати"}],
        "tip_topics": [{"key": "sample", "title": "Sample"}, {"key": "later", "title": "Later"}],
        "tips": [{"key": "a-tip", "topic": "sample", "title": "A tip", "text": "Why.",
                  "examples": [{"right": "right", "note": "note", "wrong": "wrong"}]}],
    }


def grow(data: dict, path: Path) -> tuple:
    """Write the data to a file and seed the database at this path from it."""
    file = SANDBOX / "material.json"
    file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return seed.seed(seed.load(file), path)


def total(report: dict, outcome: str) -> int:
    return sum(len(done[outcome]) for done in report.values())


def contents() -> dict:
    """Everything in the database the app is using, table by table."""
    tables = [row["name"] for row in db.query(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return {table: db.query(f"SELECT * FROM {table} ORDER BY rowid") for table in tables}


def record(data: dict, section: str, key: str) -> dict:
    return next(item for item in data[section] if item["key"] == key)


def seeding(test):
    """Give the test a folder of its own, then put the tests' database back."""
    def run():
        folder = Path(tempfile.mkdtemp(dir=SANDBOX))
        try:
            test(folder)
        finally:
            db.use(SANDBOX / "coach.db")
    return run


@seeding
def test_seed_empty(folder):
    print("\nSeed: an empty database, and running it again")
    from coach import book, irregular, tips
    data, path = material(), folder / "new" / "coach.db"
    report, copy = grow(data, path)
    check("the database is created, folder and all", path.exists())
    check("there was nothing to copy", copy is None)
    word = db.find_word("seedling")
    check("a word arrives whole", word["translation"] == "саджанець" and word["category"] == "Garden"
          and word["examples"][0]["uk"] == "Саджанець виріс.", str(word))
    check("it is due and not learned, like any new card",
          word["learned"] == 0 and word["reps"] == 0 and word["due"])
    lesson = db.get_material(word["material_id"])
    check("it points at its lesson", lesson and lesson["title"] == "Phrases")
    trees = db.list_collections()
    check("the collection holds its words", trees[0]["name"] == "Trees" and trees[0]["words"] == 2)
    check("the app's own categories are not doubled",
          len([n for n in db.category_names() if n.lower() == "other"]) == 1)
    check("the verbs are read from the database",
          [v["base"] for g in irregular.listing()["groups"] for v in g["verbs"]]
          == ["broadcast", "hang", "forgive"])
    check("a topic with no tips yet is not drawn",
          [g["key"] for g in tips.listing()["groups"]] == ["sample"])
    names = {item["id"] for kind in book.STORED for item in book._all(kind)}
    check("every exercise is there, under the name its answer is kept by",
          names == {item["key"] for item in data["exercises"]})

    before = contents()
    report, copy = grow(data, path)
    check("a second run adds and updates nothing",
          total(report, "added") == total(report, "updated") == 0, seed.summary(report))
    check("and leaves every row as it was", contents() == before)
    check("and keeps no copy, as nothing was written",
          copy is None and not list((path.parent / "backups").glob("*.db")))

    data["words"].append({"key": "hedge", "term": "hedge", "translation": "живопліт"})
    data["tips"].append({"key": "b-tip", "topic": "later", "title": "Another"})
    tips.set_known("a-tip", True)
    report, copy = grow(data, path)
    check("new records are added, and nothing else", total(report, "added") == 2, seed.summary(report))
    record(data, "tips", "a-tip")["text"] = "Why not."
    grow(data, path)
    marked = tips.listing()["groups"][0]["tips"][0]
    check("a known tip stays known when its text changes in the file",
          marked["known"] and marked["text"] == "Why not.", str(marked))
    check("a copy is made before writing", copy and copy.exists())
    with sqlite3.connect(copy) as old:
        check("and it holds the database as it was",
              old.execute("SELECT COUNT(*) FROM words").fetchone()[0] == 2)
    old.close()


@seeding
def test_seed_deleted(folder):
    print("\nSeed: what was deleted stays deleted")
    data, path = material(), folder / "coach.db"
    grow(data, path)
    token = db.delete_word(db.find_word("orchard")["id"])
    db.delete_material(db.list_materials()[0]["id"])
    seedling = db.find_word("seedling")["id"]
    db.set_word_collection(seedling, db.list_collections()[0]["id"], False)
    for table, key in (("irregular_verbs", "hang"), ("tips", "a-tip")):
        db.execute(f"DELETE FROM {table} WHERE key = ?", (key,))
    db.execute("DELETE FROM book_exercises WHERE item = 'x0-domake-a mess'")
    before = contents()
    report, _ = grow(data, path)
    check("nothing deleted comes back", total(report, "added") == 0 and contents() == before,
          seed.summary(report))
    record(data, "words", "orchard")["translation"] = "плодовий сад"
    record(data, "verbs", "hang")["note"] = "інша примітка"
    grow(data, path)
    check("not even when the record changes in the file", contents() == before)
    db.restore(token)
    report, _ = grow(data, path)
    check("a word she brought back herself follows the file again",
          db.find_word("orchard")["translation"] == "плодовий сад", seed.summary(report))

    garden = next(c for c in db.list_categories() if c["name"] == "Garden")
    db.delete_category(garden["id"])
    data["words"].append({"key": "shrub", "term": "shrub", "category": "garden"})
    grow(data, path)
    check("a new word of a deleted category goes to the fallback one",
          db.find_word("shrub")["category"] == "Other")
    record(data, "words", "shrub")["translation"] = "кущ"
    grow(data, path)
    check("and that is not taken for an edit of hers", db.find_word("shrub")["translation"] == "кущ")


@seeding
def test_seed_edited(folder):
    print("\nSeed: what was edited is left alone")
    from coach import book
    data, path = material(), folder / "coach.db"
    grow(data, path)
    orchard = db.find_word("orchard")["id"]
    db.execute("UPDATE words SET translation = 'мій переклад' WHERE id = ?", (orchard,))
    seedling = db.find_word("seedling")["id"]
    db.set_favorite(seedling, True)
    db.postpone_word(seedling)
    db.execute("UPDATE words SET note = 'моя нотатка' WHERE id = ?", (seedling,))
    book.save_answer(0, "domake", "x0-domake-money", "make", "right")

    record(data, "words", "orchard")["translation"] = "плодовий сад"
    record(data, "words", "seedling")["translation"] = "молода рослина"
    record(data, "exercises", "x0-domake-money").update(note="заробити гроші", prompt="____ some money")
    record(data, "categories", "garden")["name"] = "In the garden"
    report, _ = grow(data, path)
    check("her translation is kept", db.get_word(orchard)["translation"] == "мій переклад")
    check("and the run says so", report["words"]["kept"] == ["orchard"], seed.summary(report))
    word = db.get_word(seedling)
    check("reviewing a card is not editing it: it is updated", word["translation"] == "молода рослина")
    check("without touching her marks", word["favorite"] == 1 and word["reps"] == 1
          and word["note"] == "моя нотатка", str(word))
    money = next(i for i in book._all("domake") if i["id"] == "x0-domake-money")
    check("a reworded exercise keeps its answer",
          money["note"] == "заробити гроші" and money["given"], str(money))
    check("a renamed category takes its cards along",
          word["category"] == "In the garden" and "Garden" not in db.category_names())
    check("the report lists what was updated", total(report, "updated") == 3, seed.summary(report))
    before = contents()
    grow(data, path)
    check("after that there is nothing left to do", contents() == before)

    db.rename_word(orchard, "fruit garden")
    db.add_word(card("sapling"))
    record(data, "words", "seedling")["term"] = "sapling"
    report, _ = grow(data, path)
    check("a new name that is already another card's changes neither",
          db.get_word(seedling)["term"] == "a seedling" and report["words"]["kept"], seed.summary(report))


@seeding
def test_seed_old_name(folder):
    print("\nSeed: a new record under a name another one has given up")
    for order in ("after", "before"):
        data, path = material(), folder / order / "coach.db"
        grow(data, path)
        ids = {"word": db.find_word("orchard")["id"], "lesson": db.list_materials()[0]["id"]}
        fresh = {"words": {"key": "orchard-2", "term": "orchard", "category": "garden-2"},
                 "collections": {"key": "trees-2", "name": "Trees"},
                 "categories": {"key": "garden-2", "name": "Garden"},
                 "lessons": {"key": "phrases-2", "title": "Phrases", "lesson": {"items": []}}}
        record(data, "words", "orchard")["term"] = "fruit garden"
        record(data, "collections", "trees")["name"] = "All trees"
        record(data, "categories", "garden")["name"] = "In the garden"
        record(data, "lessons", "phrases")["title"] = "Old phrases"
        for section, item in fresh.items():
            data[section].insert(len(data[section]) if order == "after" else 0, item)
        data["word_collections"].append(
            {"key": "orchard-2|trees-2", "word": "orchard-2", "collection": "trees-2"})
        report, _ = grow(data, path)
        new = db.find_word("orchard")
        check(f"{order} the old one: both words are there",
              new and new["id"] != ids["word"]
              and db.get_word(ids["word"])["term"] == "fruit garden", seed.summary(report))
        check(f"{order}: each in its own category", new and new["category"] == "Garden"
              and db.get_word(ids["word"])["category"] == "In the garden")
        check(f"{order}: the collections hold their own words",
              {c["name"]: c["words"] for c in db.list_collections()} == {"All trees": 2, "Trees": 1},
              str(db.list_collections()))
        check(f"{order}: both lessons are there",
              sorted(m["title"] for m in db.list_materials()) == ["Old phrases", "Phrases"]
              and db.get_material(ids["lesson"])["title"] == "Old phrases")
        before = contents()
        report, _ = grow(data, path)
        check(f"{order}: and the next run has nothing to do", contents() == before, seed.summary(report))

    # The old record could not be renamed, so its name is not free after all
    data, path = material(), folder / "taken" / "coach.db"
    grow(data, path)
    blocker = db.add_word(card("fruit garden"))
    record(data, "words", "orchard")["term"] = "fruit garden"
    data["words"].append({"key": "orchard-2", "term": "orchard"})
    report, _ = grow(data, path)
    check("a name still in use is reported, not passed off as applied",
          report["words"]["clash"] == ["orchard"] and "orchard" in seed.summary(report)
          and not db.query("SELECT 1 FROM seed_applied WHERE key = 'orchard-2'"), seed.summary(report))
    db.delete_word(blocker)
    grow(data, path)
    check("and the record is added once the name is free",
          db.find_word("orchard") and db.find_word("fruit garden"))


@seeding
def test_seed_existing(folder):
    print("\nSeed: a database made before seed.py")
    from coach import book
    data, path = material(), folder / "coach.db"
    # What an old database looks like: rows of its own, exercises with no name,
    # none of the new tables, and answers already given
    db.use(path)
    db.init()
    db.add_word(card("filler"))
    same = db.add_word({"term": "orchard", "translation_uk": "сад", "category": "Garden"})
    hers = db.add_word(card("the seedling", translation_uk="моє"))
    db.set_learned(same, True)
    db.log_activity("learned", same)
    lesson = db.add_material("phrases", "text", "мій текст", "", {"title": "Mine"})
    db.set_material_notes(lesson, "мої нотатки")
    db.execute("DROP INDEX book_exercises_item")
    db.execute("ALTER TABLE book_exercises DROP COLUMN item")
    for place, (prompt, answer) in enumerate((("____ the bed", "make"), ("____ money", "make")), 1):
        db.execute("INSERT INTO book_exercises (unit, kind, position, prompt, options, answer)"
                   " VALUES (0, 'domake', ?, ?, '[\"do\", \"make\"]', ?)", (place, prompt, answer))
    db.execute("INSERT INTO book_exercises (unit, kind, position, prompt, options, answer)"
               " VALUES (1, 'choose', 2, 'Question 2', '[\"yes\", \"no\"]', 'yes')")
    for item, unit, kind in (("x0-domake-money", 0, "domake"), ("x1-choose-2", 1, "choose"),
                             (f"g{same}", 1, "gap")):
        db.execute("INSERT INTO book_answers (item, unit, kind, typed, state) VALUES (?,?,?,'x','right')",
                   (item, unit, kind))
    for table in ("book_words", "verb_groups", "irregular_verbs", "tip_topics", "tips", "seed_applied"):
        db.execute(f"DROP TABLE {table}")
    before = contents()

    report, copy = grow(data, path)
    after = contents()
    check("a copy is made first", copy and copy.exists())
    lost = [(table, row) for table, rows in before.items() for row in rows
            if not any(row.items() <= new.items() for new in after[table])]
    check("no row is lost or changed", not lost, str(lost[:2]))
    check("a word already there is not doubled, whatever its article",
          len([w for w in after["words"] if w["term_key"] in ("orchard", "seedling")]) == 2)
    check("nor is a lesson of the same title", len(after["materials"]) == 1)
    check("nor an exercise", len(after["book_exercises"]) == len(data["exercises"]))
    answered = {i["id"] for kind in ("domake", "choose") for i in book._all(kind) if i["given"]}
    check("the answers stay with their exercises",
          answered == {"x0-domake-money", "x1-choose-2"}, str(answered))
    check("what was here is reported as taken over", total(report, "present") >= 5, seed.summary(report))
    check("the second run finds nothing to do", grow(data, path)[1] is None and contents() == after)

    record(data, "words", "orchard")["translation"] = "плодовий сад"
    record(data, "words", "seedling")["translation"] = "молода рослина"
    grow(data, path)
    check("a row that matched the file is updated by it later",
          db.get_word(same)["translation"] == "плодовий сад" and db.get_word(same)["learned"] == 1)
    check("one that differed was hers from the start", db.get_word(hers)["translation"] == "моє")


@seeding
def test_seed_refusals(folder):
    print("\nSeed: when something is wrong")
    path = folder / "coach.db"

    def refusal(change) -> str:
        data = material()
        change(data)
        try:
            grow(data, path)
        except seed.SeedError as error:
            return str(error)
        return ""

    for name, change, word in (
            ("a key used twice", lambda d: d["words"].append(dict(d["words"][0])), "twice"),
            ("a record with no key", lambda d: d["tips"][0].pop("key"), "no key"),
            ("two keys for one word", lambda d: d["words"].append(
                {"key": "other", "term": "the orchard"}), "same"),
            ("a link to nowhere", lambda d: d["words"][0].update(category="nope"), "nope"),
            ("a misspelt field", lambda d: d["words"][0].update(translaton="x"), "translaton"),
            ("a misspelt section", lambda d: d.update(wrods=[]), "wrods"),
            ("a text where a list belongs", lambda d: d["words"][0].update(examples="x"), "a list"),
            ("an answer not among the options", lambda d: d["exercises"][0].update(answer="maybe"),
             "maybe")):
        message = refusal(change)
        check(f"{name} is refused, by name", word in message, message or "it was accepted")
    check("and the database is not even created", not path.exists())

    grow(material(), path)
    before = contents()
    data = material()
    data["words"].append({"key": "hedge", "term": "hedge"})
    real = seed._apply_links
    try:
        seed._apply_links = lambda *_: 1 / 0
        grow(data, path)
    except ZeroDivisionError:
        pass
    finally:
        seed._apply_links = real
    check("a failure halfway leaves nothing half done", contents() == before)

    other = folder / "other.db"
    with sqlite3.connect(other) as conn:
        conn.execute("CREATE TABLE invoices (id)")
    conn.close()
    try:
        grow(material(), other)
        refused = False
    except seed.SeedError:
        refused = True
    check("a database of something else is left alone", refused)

    def run(*arguments, **variables):
        return subprocess.run([sys.executable, str(ROOT / "seed.py"), *map(str, arguments)],
                              capture_output=True, text=True, encoding="utf-8", cwd=folder,
                              env={**os.environ, "PYTHONIOENCODING": "utf-8", **variables})

    missing = run("--data", folder / "seed_data.json", "--db", folder / "never.db")
    check("with no data file it says what is missing",
          missing.returncode == 1 and "There is no seed_data.json" in missing.stdout
          and "Traceback" not in missing.stderr, missing.stdout + missing.stderr)
    check("and does not make a database", not (folder / "never.db").exists())
    file = SANDBOX / "material.json"
    done = run("--data", file, COACH_DB=str(folder / "by-variable.db"))
    check("COACH_DB says which database",
          done.returncode == 0 and (folder / "by-variable.db").exists(), done.stdout + done.stderr)
    check("what was added is printed", "Added: " in done.stdout and "orchard" in done.stdout, done.stdout)
    run("--data", file, "--db", folder / "by-option.db", COACH_DB=str(folder / "not-this.db"))
    check("--db goes before it",
          (folder / "by-option.db").exists() and not (folder / "not-this.db").exists())
    app = subprocess.run([sys.executable, "-c", "from coach import db; print(db.DB)"],
                         capture_output=True, text=True, encoding="utf-8", cwd=ROOT,
                         env={**os.environ, "PYTHONIOENCODING": "utf-8",
                              "COACH_DB": str(folder / "by-variable.db")})
    check("the app reads the same variable",
          Path(app.stdout.strip()) == (folder / "by-variable.db").resolve(), app.stdout + app.stderr)


# ---------- Database ----------

def test_db():
    print("\nDatabase")
    db.init()
    check("init creates the database", db.DB.exists())

    columns = {row["name"] for row in db.query("PRAGMA table_info(words)")}
    check("the term_key column exists", "term_key" in columns)
    indexes = {row["name"] for row in db.query("SELECT name FROM sqlite_master WHERE type='index'")}
    check("the indexes exist", {"words_term_key", "words_due", "words_favorite"} <= indexes,
          f"only {sorted(indexes)} are there")
    mode = db.query("PRAGMA journal_mode")[0]["journal_mode"]
    check("the journal is in WAL mode", mode.lower() == "wal", mode)

    word_id = db.add_word(card("deploy"))
    check("a word is added", bool(word_id))
    check("term_key is filled in",
          db.query("SELECT term_key FROM words WHERE id = ?", (word_id,))[0]["term_key"] == "deploy")

    check("a duplicate is not added", db.add_word(card("deploy")) is None)
    check("a duplicate with an article is not added", db.add_word(card("to deploy")) is None)
    check("find_word finds a different spelling", (db.find_word("To Deploy") or {}).get("id") == word_id)

    db.rename_word(word_id, "roll out")
    check("renaming updates the key",
          db.query("SELECT term_key FROM words WHERE id = ?", (word_id,))[0]["term_key"] == "roll out")
    check("after renaming it is found under the new name", (db.find_word("roll out") or {}).get("id") == word_id)
    db.rename_word(word_id, "deploy")


def test_review():
    print("\nReviews")
    first = db.find_word("deploy")["id"]
    second = db.add_word(card("refactor"))
    check("two words are due", db.due_count() == 2, str(db.due_count()))

    result = db.postpone_word(first)
    check("the first postponement is one day", result and result["days"] == 1, str(result))
    check("a postponed card left the queue", db.due_count() == 1, str(db.due_count()))
    check("but it stays in study", len(db.study_words()) == 2)

    check("the second postponement is longer", db.postpone_word(first)["days"] == 3)
    check("the third postponement is longer still", db.postpone_word(first)["days"] == 7)

    db.resume_word(first)
    check("resume puts the card back in the queue", db.due_count() == 2)
    check("resume resets the ladder", db.postpone_word(first)["days"] == 1)

    check("resume_all brings back everything postponed", db.resume_all() == 1)
    check("after resume_all the queue is full", db.due_count() == 2)

    db.set_learned(second, True)
    check("a learned word leaves the queue", db.due_count() == 1)
    check("a learned word shows in its own deck", [w["id"] for w in db.learned_words()] == [second])
    db.set_learned(second, False)
    check("a learned word comes back", db.due_count() == 2)

    db.set_favorite(second, True)
    check("a favourite lands in its deck", [w["id"] for w in db.favorite_words()] == [second])
    # Favourites ignore the due date: a postponed word must stay in the deck
    db.postpone_word(second)
    check("a postponed favourite stays in favourites", len(db.favorite_words()) == 1)
    db.resume_word(second)
    db.set_favorite(second, False)


def test_progress():
    print("\nToday's progress")
    db.execute("DELETE FROM activity")
    check("it starts at zero", db.today_progress()["done"] == 0)

    word_id = db.find_word("deploy")["id"]
    db.log_activity("postponed", word_id)
    db.log_activity("learned", word_id)
    progress = db.today_progress()
    check("it counts the postponed ones", progress["postponed"] == 1, str(progress))
    check("it counts the learned ones", progress["learned"] == 1, str(progress))
    check("the total is the sum", progress["done"] == 2, str(progress))
    check("a streak of one day", progress["streak"] == 1, str(progress))

    # Three days in a row ending today
    from datetime import date as _date, timedelta as _td
    for back in (1, 2):
        db.execute("INSERT INTO activity (day, action) VALUES (?,?)",
                   ((_date.today() - _td(days=back)).isoformat(), "learned"))
    check("the streak counts earlier days", db.today_progress()["streak"] == 3,
          str(db.today_progress()))

    # A missed day breaks the streak
    db.execute("INSERT INTO activity (day, action) VALUES (?,?)",
               ((_date.today() - _td(days=5)).isoformat(), "learned"))
    check("a missed day breaks the streak", db.today_progress()["streak"] == 3,
          str(db.today_progress()))

    # With nothing done today, the streak is counted from yesterday
    db.execute("DELETE FROM activity WHERE day = ?", (_date.today().isoformat(),))
    check("the streak holds until the end of the next day", db.today_progress()["streak"] == 2,
          str(db.today_progress()))
    db.execute("DELETE FROM activity")


def test_collections():
    print("\nCollections")
    word_id = db.find_word("deploy")["id"]
    collection_id = db.add_collection("Interview prep")
    check("a collection is created", bool(collection_id))
    check("a word is added to a collection", db.set_word_collection(word_id, collection_id, True))
    check("the collection shows on the card", collection_id in db.get_word(word_id)["collections"])
    check("the collection counter is right",
          [c["words"] for c in db.list_collections() if c["id"] == collection_id] == [1])
    check("the collection's deck is not empty", len(db.due_words(collection_id)) == 1)

    db.delete_collection(collection_id)
    check("the word stays after its collection is deleted", bool(db.get_word(word_id)))
    check("the link was removed", db.get_word(word_id)["collections"] == [])


def test_undo():
    print("\nUndoing a deletion")
    word_id = db.add_word(card("rollback", translation_uk="rollback"))
    collection_id = db.add_collection("Undo test")
    db.set_word_collection(word_id, collection_id, True)
    db.execute("UPDATE words SET note = ?, favorite = 1 WHERE id = ?", ("my note", word_id))

    token = db.delete_word(word_id)
    check("deleting returns a key", bool(token), str(token))
    check("the word is really gone", db.get_word(word_id) is None)

    check("the restore worked", db.restore(token) == "word")
    back = db.get_word(word_id)
    check("the word is back with the same id", back and back["term"] == "rollback")
    check("the note survived", back["note"] == "my note")
    check("the star survived", back["favorite"] == 1)
    check("the collection came back", collection_id in back["collections"])
    check("the key works once", db.restore(token) is None)

    # A collection: the words stay, the links come back
    token = db.delete_collection(collection_id)
    check("deleting a collection returns a key", bool(token))
    check("the word remained after the collection was deleted", bool(db.get_word(word_id)))
    check("the collection was restored", db.restore(token) == "collection")
    check("the word is in the collection again", collection_id in db.get_word(word_id)["collections"])
    db.delete_collection(collection_id)

    # A category: the words move to the fallback one and come back
    category_id = db.add_category("Undo cat")
    db.execute("UPDATE words SET category = ? WHERE id = ?", ("Undo cat", word_id))
    token = db.delete_category(category_id)
    check("deleting a category returns a key", bool(token))
    check("the word moved to the fallback category",
          db.get_word(word_id)["category"].lower() == db.FALLBACK_CATEGORY.lower(),
          db.get_word(word_id)["category"])
    check("the category was restored", db.restore(token) == "category")
    check("the word returned to its own category", db.get_word(word_id)["category"] == "Undo cat")

    # Undo must never delete something newer to make room for the old copy
    first_id = db.add_word(card("hotfix", translation_uk="the first card"))
    db.execute("UPDATE words SET note = ? WHERE id = ?", ("written before the deletion", first_id))
    token = db.delete_word(first_id)
    db.add_word(card("hotfix", translation_uk="and another one"))
    third = db.find_word("hotfix")
    try:
        db.restore(token)
        check("Undo refuses when the word is back", False, "it restored anyway")
    except db.RestoreConflict as clash:
        check("Undo refuses when the word is back", True)
        check("and says which card is in the way", "hotfix" in str(clash), str(clash))
    check("the newer card is untouched", db.get_word(third["id"])["translation"] == "and another one")
    check("the key still works later", bool(db.query(
        "SELECT 1 FROM trash WHERE token = ?", (token,))))
    db.delete_word(third["id"])
    check("once the way is clear the old card comes back", db.restore(token) == "word")
    check("with its own note", db.find_word("hotfix")["note"] == "written before the deletion")

    # A restore never leaves a membership pointing at nothing
    check("no orphan memberships", db.sweep_orphans() == 0)
    db.execute("INSERT OR IGNORE INTO word_collections (word_id, collection_id) VALUES (?,?)",
               (999999, 999999))
    check("a stray membership is swept up", db.sweep_orphans() == 1)
    db.delete_word(db.find_word("hotfix")["id"])   # leave the name free for later tests

    # A lesson
    material_id = db.add_material("Undo lesson", "text", "x", "", {"level": "B1", "words": []})
    token = db.delete_material(material_id)
    check("deleting a lesson returns a key", bool(token))
    check("the lesson is gone", db.get_material(material_id) is None)
    check("the lesson was restored", db.restore(token) == "material")
    check("the lesson is back", (db.get_material(material_id) or {}).get("title") == "Undo lesson")

    check("an unknown key breaks nothing", db.restore("no such key") is None)
    db.delete_word(word_id)
    db.delete_material(material_id)
    db.execute("DELETE FROM trash")


def test_tools():
    print("\nAssistant tools")
    from coach import tools as toolkit
    toolkit.db = db
    workspace = toolkit.Workspace()
    by_name = {t.__name__: t for t in toolkit.build_tools(workspace)}
    check("every tool is there",
          {"find_word", "search_words", "list_collections", "add_card",
           "create_collection", "add_to_collection", "set_level", "delete_card"} <= set(by_name),
          str(sorted(by_name)))
    check("each one has a description for the model",
          all((t.__doc__ or "").strip() for t in by_name.values()))

    # Reading is always allowed
    check("find_word finds what is there", by_name["find_word"]("deploy")["found"] is True)
    check("find_word invents nothing that is missing", by_name["find_word"]("zzz nothing")["found"] is False)
    check("search_words searches the translations", by_name["search_words"]("translation")["count"] >= 1)
    check("vocabulary_stats counts", by_name["vocabulary_stats"]()["words"] == len(db.list_words()))

    # Writing is locked until it is confirmed
    before = len(db.list_words())
    locked = by_name["add_card"]("brand new phrase")
    check("add_card writes nothing before confirmation", locked["ok"] is False and locked["reason"] == "not confirmed",
          str(locked))
    check("and it tells the model what to do next", "Confirm" in locked.get("what_to_do", ""))
    check("create_collection is locked too",
          by_name["create_collection"]("Blocked")["ok"] is False)
    check("delete_card is locked too", by_name["delete_card"]("deploy")["ok"] is False)
    check("the database did not change", len(db.list_words()) == before)

    # After confirmation
    workspace.writes_allowed = True
    created = by_name["create_collection"]("Tool test")
    check("a collection is created after confirmation", created["ok"] is True, str(created))
    check("a duplicate collection is refused",
          by_name["create_collection"]("tool test")["ok"] is False)

    # A duplicate is not added, however much the model insists
    duplicate = by_name["add_card"]("deploy")
    check("add_card refuses a duplicate",
          duplicate["ok"] is False and duplicate["reason"] == "already in the vocabulary",
          str(duplicate))
    check("and it names the existing card", duplicate.get("existing_term") == "deploy")
    check("nothing was added", len(db.list_words()) == before)

    # Moving and the level work on cards that exist
    moved = by_name["add_to_collection"]("deploy", "Tool test")
    check("a word is put into a collection", moved["ok"] is True, str(moved))
    check("the collection shows on the card",
          any(c["name"] == "Tool test" and c["words"] == 1 for c in db.list_collections()))
    check("add_to_collection refuses an unknown word",
          by_name["add_to_collection"]("zzz nothing", "Tool test")["ok"] is False)
    check("set_level changes the level", by_name["set_level"]("deploy", "c1")["ok"] is True)
    check("the level really changed", db.find_word("deploy")["level"] == "C1")
    check("set_level rejects a made-up level",
          by_name["set_level"]("deploy", "Z9")["ok"] is False)

    # Deleting leaves an undo key
    temp_id = db.add_word(card("throwaway"))
    removed = by_name["delete_card"]("throwaway")
    check("delete_card removes the card", removed["ok"] is True and db.find_word("throwaway") is None)
    check("and it leaves a key for Undo", removed["undo"] is True and workspace.undo_tokens)
    db.restore(workspace.undo_tokens[-1])
    check("Undo brings the card back", db.find_word("throwaway") is not None)
    db.delete_word(db.find_word("throwaway")["id"])

    # The action log is what the interface will show
    kinds = {a["kind"] for a in workspace.actions}
    check("the log recorded the actions", {"collection", "moved", "level", "deleted"} <= kinds, str(kinds))
    check("refused actions stay out of the log",
          not any("brand new phrase" in a["detail"] for a in workspace.actions))

    for collection in db.list_collections():
        if collection["name"] == "Tool test":
            db.delete_collection(collection["id"])
    db.execute("DELETE FROM trash")


def test_agent_plan_and_memory():
    print("\nAssistant plan and memory")
    from coach import tools as toolkit
    toolkit.db = db
    db.plan_clear()
    db.execute("DELETE FROM agent_notes")
    workspace = toolkit.Workspace()
    by_name = {t.__name__: t for t in toolkit.build_tools(workspace)}

    # A plan is a write: locked until confirmation
    check("plan_tasks is locked before confirmation",
          by_name["plan_tasks"](["a", "b"])["ok"] is False)
    check("the database holds no plan", db.plan_progress()["total"] == 0)
    workspace.writes_allowed = True

    made = by_name["plan_tasks"](["check airport", "add boarding pass", "report back"])
    check("a plan is written", made["ok"] is True and made["steps"] == 3, str(made))
    check("empty steps are dropped", by_name["plan_tasks"]([" ", ""])["ok"] is False)
    check("the plan survived the empty attempt", db.plan_progress()["total"] == 3)

    first = by_name["next_task"]()
    check("next_task gives the first step",
          first["plan_finished"] is False and first["title"] == "check airport", str(first))
    check("finish_task closes it", by_name["finish_task"](first["id"], "already there")["ok"] is True)
    second = by_name["next_task"]()
    check("next_task moves on", second["title"] == "add boarding pass", str(second))
    check("progress is counted", second["done"] == 1 and second["pending"] == 2, str(second))

    check("fail_task records why",
          by_name["fail_task"](second["id"], "the model returned nothing")["ok"] is True)
    check("a failed step is not offered again",
          by_name["next_task"]()["title"] == "report back")
    check("failures are counted apart", db.plan_progress()["failed"] == 1)
    check("finish_task refuses an unknown step",
          by_name["finish_task"](99999, "x")["ok"] is False)

    # The plan outlives the session: that is what Continue rests on
    from coach.assistant import Assistant
    session = Assistant()
    session.confirm()
    check("the open plan reaches the prompt", "A plan is already under way" in session._prompt())
    check("the prompt names the remaining step", "report back" in session._prompt())
    session.reset()
    check("New session keeps the plan", db.plan_progress()["pending"] == 1)

    # Memory
    check("remember keeps a rule",
          by_name["remember"]("phrasal verbs always go to the Phrasal verbs collection")["ok"] is True)
    check("the same rule is not kept twice",
          by_name["remember"]("Phrasal verbs always go to the PHRASAL VERBS collection")["ok"] is False)
    notes = by_name["list_notes"]()["notes"]
    check("the rule is listed", len(notes) == 1, str(notes))
    check("rules reach the prompt", "Standing rules" in Assistant()._prompt())
    check("forget_note drops it", by_name["forget_note"](notes[0]["id"])["ok"] is True)
    check("nothing is left", by_name["list_notes"]()["notes"] == [])
    check("forget_note refuses an unknown id", by_name["forget_note"](99999)["ok"] is False)

    # Dropping a plan by hand is a deletion like any other: it has to be undoable
    db.plan_clear()
    db.plan_add(["one", "two"])
    db.plan_close(db.plan_next()["id"], "done", "first one")
    token = db.plan_drop()
    check("dropping the plan gives an undo key", bool(token))
    check("the plan is gone", db.plan_progress()["total"] == 0)
    check("undo restores it", db.restore(token) == "plan")
    restored = db.plan_progress()
    check("both steps are back", restored["total"] == 2, str(restored))
    check("the finished step stayed finished", restored["done"] == 1, str(restored))
    check("the result of the step survived",
          db.plan_list()[0]["result"] == "first one", str(db.plan_list()[0]))
    check("the key works only once", db.restore(token) is None)
    db.plan_clear()
    check("dropping nothing gives no key", db.plan_drop() is None)


def test_agent_verify():
    print("\nAssistant self-check")
    from coach import tools as toolkit
    toolkit.db = db
    workspace = toolkit.Workspace()
    workspace.writes_allowed = True
    by_name = {t.__name__: t for t in toolkit.build_tools(workspace)}

    by_name["create_collection"]("Verify test")
    check("a real change passes the check", workspace.verify() == [], str(workspace.verify()))

    # A claim with nothing behind it has to show up
    workspace.note("card", "never added this word")
    problems = workspace.verify()
    check("an invented card is caught", len(problems) == 1, str(problems))
    check("the check names it", problems[0]["what"] == "never added this word", str(problems[0]))

    workspace.reset_actions()
    workspace.note("collection", "no such collection")
    check("an invented collection is caught", len(workspace.verify()) == 1)
    workspace.reset_actions()
    workspace.note("remembered", "a rule that was never kept")
    check("an unkept rule is caught", len(workspace.verify()) == 1)

    for collection in db.list_collections():
        if collection["name"] == "Verify test":
            db.delete_collection(collection["id"])
    db.execute("DELETE FROM trash")


def test_assistant_session():
    print("\nAssistant session")
    from coach.assistant import Assistant
    session = Assistant()
    check("a new session starts with writing locked",
          session.workspace.writes_allowed is False)
    session.confirm()
    check("confirm unlocks writing", session.workspace.writes_allowed is True)
    session.history = [{"role": "assistant", "text": "x"}, {"role": "user", "text": "y"}]
    check("the window starts with a user message", session._window()[0]["role"] == "user")
    session.reset()
    check("reset locks writing again", session.workspace.writes_allowed is False)
    check("reset clears the history", session.history == [])


def test_backup_export():
    print("\nBackup and export")
    copy = db.backup()
    check("the backup was made", copy and copy.exists(), str(copy))
    check("the backup opens as a database",
          bool(__import__("sqlite3").connect(copy).execute("SELECT COUNT(*) FROM words").fetchone()))

    # Over the backup limit, the oldest have to go
    for day in range(1, db.KEEP_BACKUPS + 4):
        (db.BACKUPS / f"coach-2020-01-{day:02d}.db").write_bytes(b"")
    db.backup()
    check("old backups are cleared away",
          len(list(db.BACKUPS.glob("coach-*.db"))) == db.KEEP_BACKUPS,
          str(len(list(db.BACKUPS.glob("coach-*.db")))))

    data = db.export_all()
    check("the export holds the words", any(w["term"] == "deploy" for w in data["words"]))
    check("the export holds the categories", "Other" in data["categories"])
    check("the export is valid JSON", isinstance(json.loads(json.dumps(data, ensure_ascii=False)), dict))


def test_quiz():
    print("\nQuizzes from the vocabulary")
    from coach.quiz import build_quiz
    for term in ("ship", "merge", "revert", "squash"):
        db.add_word(card(term, translation_uk=f"translation of {term}"))
    questions = build_quiz(db.list_words(), "choice", count=3)
    check("a quiz is built", len(questions) == 3, str(len(questions)))
    check("every question holds its right answer",
          all(q["answer"] in q["options"] for q in questions))
    check("the options do not repeat",
          all(len(set(q["options"])) == len(q["options"]) for q in questions))

    import web
    drawn = [f"quizword{n}" for n in range(30)]
    for term in drawn:
        db.add_word(card(term, translation_uk=f"переклад {term}"))
    db.add_word(card("quizstub", translation_uk="без прикладів", examples=[]))
    read_all, db.list_words = db.list_words, lambda: check("a quiz does not read every card", False) or []
    try:
        for kind in ("choice", "gap"):
            check(f"a full {kind} quiz comes from the drawn cards alone",
                  len(web.quiz({"kind": kind})["questions"]) == web.QUIZ_SIZE)
    finally:
        db.list_words = read_all
    check("cards without examples stay out of a gap quiz",
          "quizstub" not in [w["term"] for w in db.random_words(10000, complete_only=True)]
          and "quizstub" in [w["term"] for w in db.random_words(10000)])
    draw, db.random_words = db.random_words, lambda *a, **k: []
    try:
        check("an unlucky draw falls back to the whole vocabulary",
              len(web.quiz({"kind": "choice"})["questions"]) == web.QUIZ_SIZE)
    finally:
        db.random_words = draw
    for term in drawn + ["quizstub"]:
        db.delete_word(db.find_word(term)["id"])


def test_one_connection():
    print("\nOne connection for one request")
    opened, real = [], db.connect
    def counting():
        opened.append(threading.get_ident())
        return real()
    db.connect = counting
    try:
        with db.session():
            check("a session opens nothing until it is needed", not opened)
            db.query("SELECT 1")
            with db.session():
                db.query("SELECT 1")
            word_id = db.add_word(card("sessionword"))
            check("everything inside goes over one connection", len(opened) == 1, str(len(opened)))
            conn = real()
            seen = conn.execute("SELECT 1 FROM words WHERE id = ?", (word_id,)).fetchone()
            conn.close()
            check("a write is saved at once, not when the session ends", bool(seen))
            try:
                db.execute("INSERT INTO words (id, term) VALUES (?, 'x')", (word_id,))
            except sqlite3.IntegrityError:
                pass
            check("a failed write leaves the connection usable",
                  db.find_word("sessionword") is not None)
            other = threading.Thread(target=lambda: db.query("SELECT 1"))
            other.start(); other.join()
            check("another thread does not share it", len(set(opened)) == 2)
            home = db.DB
            try:
                db.use(SANDBOX / "elsewhere" / "coach.db")
                check("moving to another file mid-session moves the queries too",
                      db.query("SELECT name FROM sqlite_master") == [])
            finally:
                db.use(home)
            check("and back again", db.find_word("sessionword") is not None)
        before = len(opened)
        db.query("SELECT 1"); db.query("SELECT 1")
        check("outside a session every call has its own", len(opened) == before + 2)
    finally:
        db.connect = real

    collection = db.add_collection("session set")
    db.set_word_collection(word_id, collection, True)
    check("a single card knows its collections",
          db.get_word(word_id)["collections"] == [collection])
    few, db.FEW_WORDS = db.FEW_WORDS, 0
    try:
        check("and a long list finds the same ones",
              next(w for w in db.list_words() if w["id"] == word_id)["collections"] == [collection])
    finally:
        db.FEW_WORDS = few
    check("no cards, no lookup trouble", db._with_collections([]) == [])
    db.delete_collection(collection)
    db.delete_word(word_id)


def test_cards_open_lazily():
    """A card in the list is only its line; the rest is built when it opens."""
    print("\nThe inside of a card is built on opening")
    node = shutil.which("node")
    if not node:
        print("  skip node is not installed")
        return
    page = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    code = (page[page.index("function refreshCard("):page.index("/** Clear the filters, open")]
            + page[page.index("function wordCard("):page.index("/** The card's examples; the form for your own")])
    script = """
let built = 0;
function h(tag, attrs, ...children) {
  const on = Object.fromEntries(Object.entries(attrs || {}).filter(([k]) => k.startsWith('on')));
  return {tag, on, open: false, children: children.flat().filter(Boolean),
          append(child) { this.children.push(child); }, replaceWith() {}};
}
const meta = {categories: [], levels: []};
const termEditor = () => [], starButton = () => null, speakButton = () => null, relatedBlock = () => null,
      enrichBlock = () => null, noteBox = () => null, collectionsBlock = () => null;
const exampleBox = (w) => { built++; return h('p', null, w.note); };
""" + code + """
const w = {term: 'word', examples: [], translation: 'слово'}, out = {};
const a = wordCard(w); out.closed = [a.children.length, built];
a.children[0].on.onclick(); a.on.ontoggle(); out.opened = [a.children.length, built];
const b = wordCard(w); b.openCard(); out.code = [b.open, b.children.length];
const c = refreshCard(b, w); out.redrawnOpen = [c.open, c.children.length];
const d = refreshCard(wordCard(w), w); out.redrawnClosed = [d.open, d.children.length];
console.log(JSON.stringify(out));
"""
    run = subprocess.run([node, "-"], input=script, capture_output=True, text=True,
                         encoding="utf-8", timeout=30)
    check("the card runs outside the page", run.returncode == 0, run.stderr[-600:])
    if run.returncode:
        return
    out = json.loads(run.stdout)
    check("a closed card is only its line", out["closed"] == [1, 0], str(out))
    check("a click builds the inside, once", out["opened"] == [2, 1], str(out))
    check("a card opened by the app is filled too", out["code"] == [True, 2], str(out))
    check("redrawing an open card keeps it open and filled", out["redrawnOpen"] == [True, 2], str(out))
    check("redrawing a closed one builds nothing", out["redrawnClosed"] == [False, 1], str(out))


# ---------- API ----------

def test_api():
    print("\nHTTP API")
    os.environ["COACH_OPEN"] = "0"
    from http.server import ThreadingHTTPServer
    import web
    from coach import book

    web.db = db
    server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def get(path, decode=True, gzip_ok=False):
        # A browser always sends Accept-Encoding; urllib does not, so set it by hand
        request = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
        if gzip_ok:
            request.add_header("Accept-Encoding", "gzip")
        with urllib.request.urlopen(request) as response:
            body = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            return (json.loads(body) if decode else body), response

    def post(path, payload):
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", method="POST",
            data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request) as response:
                return json.loads(response.read()), response.status
        except urllib.error.HTTPError as error:
            return json.loads(error.read()), error.code

    stats, _ = get("/api/stats")
    check("stats returns the counters", {"words", "due", "postponed", "study", "learned"} <= set(stats))
    check("stats agrees with the database", stats["words"] == len(db.list_words()))
    check("stats returns today's progress",
          {"done", "learned", "postponed", "streak"} <= set(stats.get("today", {})),
          str(stats.get("today")))

    page, response = get("/", decode=False)
    check("the page is served", b"<title>English Coach" in page)
    check("the build stamp is filled in", b'data-build="dev"' not in page)
    check("the worker caches the page, not the browser",
          response.headers.get("Cache-Control") == "no-cache")

    _, response = get("/app.js", decode=False)
    check("app.js is served", response.status == 200)
    _, response = get("/app.css", decode=False)
    check("app.css is served", response.status == 200)

    words, response = get("/api/words", gzip_ok=True)
    check("gzip is on for large answers",
          response.headers.get("Content-Encoding") == "gzip",
          str(response.headers.get("Content-Encoding")))
    check("a compressed answer can be read", bool(words["words"]))
    check("Vary is declared", response.headers.get("Vary") == "Accept-Encoding")
    plain, response = get("/api/words")
    check("without Accept-Encoding the answer is uncompressed",
          response.headers.get("Content-Encoding") is None and plain["words"] == words["words"])

    export, response = get("/api/export")
    check("the export arrives as a file",
          "attachment" in (response.headers.get("Content-Disposition") or ""))
    check("the file holds words", bool(export["words"]))

    word_id = db.find_word("deploy")["id"]
    db.execute("DELETE FROM activity")
    body, status = post(f"/api/review/{word_id}", {"postpone": True})
    check("the API postpones a card", status == 200 and body.get("days") == 1, f"{status} {body}")
    after, _ = get("/api/stats")
    check("postponing counts towards today's progress", after["today"]["done"] == 1,
          str(after["today"]))
    body, status = post(f"/api/review/{word_id}", {"resume": True})
    check("the API brings a card back", status == 200 and body.get("resumed") is True, f"{status} {body}")
    body, status = post(f"/api/review/{word_id}", {})
    check("an empty action gives 400", status == 400, str(status))
    body, status = post("/api/review/999999", {"postpone": True})
    check("an unknown card gives 404", status == 404, str(status))

    body, status = post(f"/api/words/{word_id}", {"term": "refactor"})
    check("renaming onto an existing word gives 409", status == 409, f"{status} {body}")
    body, status = post(f"/api/words/{word_id}", {"level": "C1", "note": "my note"})
    check("editing a card returns the card itself", body.get("word", {}).get("level") == "C1")
    check("the note was saved", body["word"]["note"] == "my note")

    body, status = post("/api/collections", {"name": "Health & Sickness"})
    check("a collection with & is created", status == 200, f"{status} {body}")
    body, status = post("/api/collections", {"name": "health & sickness"})
    check("a duplicate collection gives 409", status == 409, str(status))

    # A search with a space and & in the address used to break the hand-written parser
    quiz, response = get("/api/quiz?kind=choice&count=3")
    check("the query string is parsed", "questions" in quiz, str(quiz)[:80])

    # Deleting through the API returns the key that brings it all back
    temp_id = db.add_word(card("hotfix", translation_uk="hotfix"))
    request = urllib.request.Request(f"http://127.0.0.1:{port}/api/words/{temp_id}", method="DELETE")
    with urllib.request.urlopen(request) as response:
        deleted = json.loads(response.read())
    check("DELETE returns an undo key", bool(deleted.get("undo")), str(deleted))
    check("the word is gone", db.get_word(temp_id) is None)
    body, status = post("/api/undo", {"token": deleted["undo"]})
    check("undo through the API brings the word back", status == 200 and body.get("kind") == "word", f"{status} {body}")
    check("the word is there", (db.get_word(temp_id) or {}).get("term") == "hotfix")
    body, status = post("/api/undo", {"token": deleted["undo"]})
    check("a used key gives 410", status == 410, str(status))
    body, status = post("/api/undo", {"token": "made-up key"})
    check("a made-up key gives 410", status == 410, str(status))
    db.delete_word(temp_id)

    # Synonyms and the word family stay words: no card is made from them
    original = web.build_card
    web.build_card = lambda term, hint="": card(term, translation_uk="тест",
        synonyms=[{"term": "quickfixsyn", "part_of_speech": "noun", "translation_uk": "латка"}],
        family=[{"term": "quickfixing", "part_of_speech": "verb", "translation_uk": "латати"}])
    try:
        body, status = post("/api/words", {"term": "quickfixword"})
        check("a new card is made", status == 200 and not body.get("existed"), f"{status} {body}")
        check("its synonyms and word family are not made into cards",
              not db.find_word("quickfixsyn") and not db.find_word("quickfixing"))
        check("they are kept on the card as words",
              [s["term"] for s in db.find_word("quickfixword") and
               db.get_word(db.find_word("quickfixword")["id"])["synonyms"]] == ["quickfixsyn"])
    finally:
        web.build_card = original
        for term in ("quickfixword", "quickfixsyn", "quickfixing"):
            if row := db.find_word(term):
                db.delete_word(row["id"])

    def no_model(term, hint=""):
        raise web.LlmError("Free request limit reached. Wait a minute and try again.")
    original = web.build_card
    web.build_card = no_model
    try:
        body, status = post("/api/words", {"term": "nomodelword"})
        check("a model error reaches the page in plain words",
              "limit" in body.get("error", ""), f"{status} {body}")
        # 503 is what the page takes for "the app is offline"
        check("and as 502, not as the app being offline", status == 502, str(status))
    finally:
        web.build_card = original

    _, status = post("/api/nonexistent", {})
    check("an unknown path gives 404", status == 404, str(status))

    # The typefaces are served from the app itself, so it looks the same offline
    font, response = get("/fonts/literata-latin-wght-normal.woff2", decode=False)
    check("a font file is served", font[:4] == b"wOF2" and response.headers["Content-Type"] == "font/woff2")
    try:
        get("/fonts/missing.woff2", decode=False)
        check("a font that is not there gives 404", False, "it was served")
    except urllib.error.HTTPError as error:
        check("a font that is not there gives 404", error.code == 404, str(error.code))

    # The exercises page asks for a kind, not a unit
    body, _ = get("/api/book")
    check("the first screen lists every kind of exercise",
          set(body.get("kinds", {})) == set(book.KINDS), str(body.get("kinds")))
    body, _ = get("/api/book?kind=choose")
    check("a kind opens a sheet of that kind", body.get("kind") == "choose", str(body)[:80])
    try:
        get("/api/book?kind=crossword")
        check("an unknown kind is refused", False, "it was served")
    except urllib.error.HTTPError as error:
        check("an unknown kind is refused", error.code == 400, str(error.code))

    # A body that is valid JSON but not an object is refused, not a 500
    for payload in ([], "text", 5):
        body, status = post("/api/words", payload)
        check(f"a {type(payload).__name__} body gives 400", status == 400, f"{status} {body}")

    # Editing something that is not there says so instead of answering ok
    body, status = post("/api/words/999999", {"note": "x"})
    check("editing a missing word gives 404", status == 404, f"{status} {body}")
    body, status = post("/api/materials/999999", {"level": "B1"})
    check("a level for a missing lesson gives 404", status == 404, f"{status} {body}")

    server.shutdown()


def test_alphabet_ignores_articles():
    print("\nA, an and the do not decide where a card sits")
    for term, uk in [("a bit", "трохи"), ("bite", "кусати"), ("the former", "перший із двох"),
                     ("format", "формат"), ("an errand", "доручення")]:
        db.add_word(card(term, translation_uk=uk))
    order = [w["term"] for w in db.study_words()
             if w["term"] in {"a bit", "bite", "the former", "format", "an errand"}]
    check("the list reads past the article",
          order == ["a bit", "bite", "an errand", "format", "the former"], str(order))
    check("the key itself carries no article", db.normalize_term("the former") == "former")
    check("and a one-word term is left alone", db.normalize_term("theme") == "theme")
    for term in ("a bit", "bite", "the former", "format", "an errand"):
        row = db.find_word(term)
        if row:
            db.delete_word(row["id"])


def test_vocabulary_letters():
    """Which letter the vocabulary shows, run as it is in the page."""
    print("\nOne letter of the vocabulary at a time")
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        print("  skip node is not installed")
        return
    page = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    code = (page[page.index("const LETTERS ="):page.index("const POS_GROUPS =")]
            + page[page.index("const MAX_FOUND ="):page.index("const findWord =")]
            + page[page.index("/** Clear the filters, open"):page.index("/** Open the word's card in the list")])
    script = code + """
const fields = {}, $ = (id) => (fields[id] = fields[id] || {});
const findWord = (term) => allWords.find((w) => w.term === term);
const show = (letters, searching) => letterToShow(new Set(letters), searching);
const out = {};
out.first = show('ABZ', false);
out.search = show('AFMT', true);
foundLetter = 'M'; out.narrowed = show('AFMT', true); out.gone = show('AF', true);
wordLetter = 'Z'; out.picked = show('ABZ', false); out.emptied = show('CB', false);
out.back = show('ABZ', false); out.symbols = show('#', false); out.nothing = show('', false);
out.wide = [looksEverywhere('mos', 15), looksEverywhere('x', 500), looksEverywhere('ти', 501), looksEverywhere('', 15)];
out.counts = [countLine(15, 15, '', 'mos'), countLine(10, 15, 'M', 'mos'),
              countLine(659, 10351, 'A', ''), countLine(1, 1, 'A', ''), countLine(0, 0, 'A', ''),
              countLine(94, 1398, 'A', 'in')];

// The list itself is stubbed: a card is there when its letter is on and nothing hides it
let hidden = false, drawn = '';
globalThis.renderWords = () => { drawn = foundLetter || wordLetter; };
globalThis.focusWord = (term) => !hidden && firstLetter({term}) === drawn;
allWords = [{term: 'a bit'}, {term: 'mosque'}];
wordLetter = 'T'; foundLetter = 'F'; out.turned = [turnToWord('mosque'), wordLetter, foundLetter];
turnToWord('a bit'); out.article = wordLetter;
hidden = true; wordLetter = 'T'; foundLetter = 'F';
out.hidden = [turnToWord('mosque'), wordLetter, foundLetter, drawn];
const run = {term: 'run', translation: 'бігти', definition: 'To move Fast', note: 'from the gym',
             examples: [{en: 'He is late.', uk: 'Він спізнюється.'}]};
out.word = ['', 'ru', 'біг', 'fast'].map((q) => matchesWord(run, q));
out.inside = ['fast', 'gym', 'late', 'спізн', 'zebra', 'he', ''].map((q) => matchesInside(run, q));
out.bare = [matchesWord({term: 'x', translation: null}, 'abc'), matchesInside({term: 'x'}, 'abc')];
out.odd = ['text', [null], [{en: 5}], {}].map((examples) => matchesInside({term: 'x', examples, note: 7}, 'abc'));
out.oddFound = matchesInside({term: 'x', examples: [null, {en: 'the abc'}]}, 'abc');
out.lines = [insideLine(1, 1, '', true), insideLine(101, 101, '', true), insideLine(3, 30, 'M', true),
             insideLine(0, 1, 'D', true), insideLine(120, 8986, 'A', false)];
hidden = false; wordPos = 'verb'; $('f-search').value = 'xyz'; $('f-status').value = 'study';
revealWord('mosque'); out.revealed = [wordLetter, foundLetter, wordPos, $('f-search').value, $('f-status').value];
console.log(JSON.stringify(out));
"""
    run = subprocess.run([node, "-"], input=script, capture_output=True, text=True,
                         encoding="utf-8", timeout=30)
    check("the letters run outside the page", run.returncode == 0, run.stderr[-600:])
    if run.returncode:
        return
    out = json.loads(run.stdout)
    check("the vocabulary opens on A", out["first"] == "A", str(out))
    check("a search looks under every letter", out["search"] == "", str(out))
    check("and can be narrowed to one", out["narrowed"] == "M" and out["gone"] == "", str(out))
    check("a letter that was picked stays", out["picked"] == "Z", str(out))
    check("when filters empty it, the first letter with cards is shown", out["emptied"] == "B", str(out))
    check("and the pick comes back with them", out["back"] == "Z", str(out))
    check("cards under no letter can still be reached", out["symbols"] == "#", str(out))
    check("an empty list keeps the pick", out["nothing"] == "Z", str(out))
    check("a search that finds up to 500 cards shows them all, a bigger one does not",
          out["wide"] == [True, True, False, False], str(out["wide"]))
    check("the line above the cards counts them", out["counts"][0] == "15 cards"
          and out["counts"][2:5] == ["659 of 10351 cards, under A", "1 card", ""], str(out["counts"]))
    check("and says how to widen a narrowed search",
          out["counts"][1] == "10 of 15 cards, under M · click M again to see them all", str(out["counts"]))
    check("and what to do when a search finds too much",
          out["counts"][5] == "94 of 1398 cards, under A · pick a letter or type more", str(out["counts"]))
    check("a search reads the word and its translation",
          out["word"] == [True, True, True, False], str(out["word"]))
    check("and the definition, the note and both sides of an example, from three letters on",
          out["inside"] == [True, True, True, True, False, False, False], str(out["inside"]))
    check("a card with nothing inside is no trouble", out["bare"] == [False, False], str(out["bare"]))
    check("examples of a wrong shape do not stop the search",
          out["odd"] == [False] * 4 and out["oddFound"] is True, str(out["odd"]))
    check("the second line counts what was found inside",
          out["lines"][:2] == ["In definitions, examples and notes: 1 card",
                           "In definitions, examples and notes: 101 cards"
                           " · the first 100 are here, type more to narrow it"], str(out["lines"]))
    check("and under one letter says how many there are in all, and how to see them",
          out["lines"][2:4] == ["In definitions, examples and notes: 3 of 30 cards, under M"
                                " · click M again to see them all",
                                "In definitions, examples and notes: 0 of 1 card, under D"
                                " · click D again to see them all"], str(out["lines"]))
    check("a click on the letter is not offered when it would not widen the list",
          out["lines"][4] == "In definitions, examples and notes: 120 of 8986 cards, under A"
                             " · the first 100 are here, type more to narrow it", str(out["lines"]))
    check("the list turns to a word's letter", out["turned"] == [True, "M", ""], str(out))
    check("reading past the article", out["article"] == "B", str(out))
    check("and turns back when another filter hides the word",
          out["hidden"] == [False, "T", "F", "F"], str(out))
    check("showing a word clears every filter", out["revealed"] == ["M", "", "", "", "all"], str(out))


def test_irregular_verbs():
    print("\nIrregular verbs")
    from coach import irregular
    grow(material(), db.DB)
    db.add_word(card("forgive", translation_uk="пробачати"))
    listing = irregular.listing()
    check("the groups come in the order of the file",
          [(g["key"], g["title"], g["note_uk"]) for g in listing["groups"]]
          == [("same", "Nothing changes", "Не змінюється"), ("ends", "All different", "")])
    check("the listing counts every verb", listing["total"] == 3, str(listing["total"]))
    check("a verb carries all its fields", listing["groups"][1]["verbs"][0]
          == {"base": "hang", "past": "hung", "participle": "hung", "uk": "вішати",
              "note": "hanged: про страту", "known": False}, str(listing["groups"][1]["verbs"][0]))
    found = [v for g in listing["groups"] for v in g["verbs"] if v["base"] == "forgive"]
    check("a verb already in the vocabulary is marked", found and found[0]["known"], str(found))
    check("and counted", listing["known"] == 1, str(listing["known"]))
    row = db.find_word("forgive")
    if row:
        db.delete_word(row["id"])


def test_tips():
    print("\nTips")
    import web
    from coach import tips
    listing = tips.listing()
    check("a tip reaches the page in the shape it draws", listing == {"groups": [
        {"key": "sample", "title": "Sample", "note_uk": "", "tips": [
            {"key": "a-tip", "known": False, "title": "A tip", "text": "Why.",
             "examples": [{"right": "right", "note": "note", "wrong": "wrong"}]}]}]}, str(listing))

    server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/api/tips") as r:
            check("the page can fetch them", json.load(r) == listing)

        def mark(body):
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_port}/api/tips/known",
                data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request) as response:
                    return response.status
            except urllib.error.HTTPError as err:
                return err.code

        def is_known():
            return tips.listing()["groups"][0]["tips"][0]["known"]

        activity = db.query("SELECT COUNT(*) AS n FROM activity")
        check("a tip can be marked as known", mark({"key": "a-tip", "known": True}) == 200 and is_known())
        check("twice is the same as once", mark({"key": "a-tip", "known": True}) == 200 and is_known())
        check("the word statistics do not move",
              db.query("SELECT COUNT(*) AS n FROM activity") == activity)
        check("and it can go back to learn",
              mark({"key": "a-tip", "known": False}) == 200 and not is_known())
        check("a tip that is not there is refused", mark({"key": "nope", "known": True}) == 404)
        check("and so is a mark that says neither", mark({"key": "a-tip", "known": "no"}) == 400)
        check("nothing is kept for either", not db.query("SELECT 1 FROM tip_known"))
    finally:
        server.shutdown()
        server.server_close()
    worker = (ROOT / "web" / "sw.js").read_text(encoding="utf-8")
    check("they are kept for offline use", "'/api/tips'" in worker)
    page = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    check("a mark made offline waits in the queue", r"/^\/api\/tips\/known$/" in page)


def test_domake_api():
    import web
    from coach import book
    server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def post(body):
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/api/book/answer",
            data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status
        except urllib.error.HTTPError as err:
            return err.code

    answer = {"kind": "domake", "item": "x0-domake-money", "typed": "make", "state": "right"}
    try:
        check("the page can keep an answer that has no unit", post({**answer, "unit": 0}) == 200)
        check("and it is counted", book.overview()["kinds"]["domake"]["right"] == 1)
        check("leaving the unit out is an error, not unit 0", post(answer) == 400)
    finally:
        server.shutdown()
        server.server_close()
        db.execute("DELETE FROM book_answers WHERE kind = 'domake'")


def test_book_exercises():
    print("\nBook exercises")
    from coach import book
    check("a word of the book knows its unit",
          book._terms() == {"appletree": 1, "appleseed": 2}, str(book._terms()))

    verbs = {"hang": ("hung", "hung")}
    # the gap: the word is cut out of its own sentence
    check("a plain word is cut out",
          book._blank("They arrived by the early train.", "arrive", verbs)
          == "They ____ by the early train.")
    check("an irregular past is recognised too",
          book._blank("My mother hung it on the wall.", "hang", verbs)
          == "My mother ____ it on the wall.")
    check("a doubled consonant is recognised",
          book._blank("He dropped the glass.", "drop", verbs) == "He ____ the glass.")
    check("a sentence without the word yields no exercise",
          book._blank("The weather is fine.", "arrive", verbs) is None)
    check("only the first mention goes, so the sentence stays readable",
          book._blank("A duck is a duck.", "duck", verbs) == "A ____ is a duck.")

    # the clue: the definition must not contain the answer
    check("the word is hidden in its own definition",
          book._mask("August comes right after July.", "August", verbs)
          == "____ comes right after July.")
    check("every mention is hidden",
          book._mask("To arrive is to arrive somewhere.", "arrive", verbs)
          == "To ____ is to ____ somewhere.")
    check("a word that merely starts the same is left alone",
          book._mask("A lover of art.", "love", verbs) == "A lover of art.",
          book._mask("A lover of art.", "love", verbs))

    # the book's own exercises, which no card can produce
    check("every written-down kind is there",
          all(book._all(kind) for kind in book.STORED))

    # do or make: the pairs that have to be learnt rather than worked out
    drill = book.sheet("domake", size=5)
    check("the sheet draws from the pairs", len(drill["items"]) == 5)
    first = drill["items"][0]
    check("the verb is the gap", first["prompt"].startswith("____ "), first["prompt"])
    check("the choice is between the two verbs", first["options"] == ["do", "make"])
    check("the meaning travels with the exercise, for afterwards",
          bool(first["note"]), str(first))
    check("the meaning is not in the question",
          first["note"] not in first["prompt"])
    check("they belong to no unit", all(i["unit"] == book.NO_UNIT for i in drill["items"]))
    book.save_answer(book.NO_UNIT, "domake", first["id"], "do", "right")
    check("an answer to a unitless exercise is kept",
          book.overview()["kinds"]["domake"]["answered"] == 1,
          str(book.overview()["kinds"]["domake"]))
    db.execute("DELETE FROM book_answers WHERE kind = 'domake'")
    failed = False
    try:
        book.save_answer(book.NO_UNIT, "gap", "g1", "", "right")
    except KeyError:
        failed = True
    check("an exercise from the book cannot go without its unit", failed)
    test_domake_api()

    first = card("appletree", translation_uk="яблуня", definition_en="An appletree grows apples.",
                 examples=[{"en": "The appletree is tall.", "uk": "Яблуня висока."}])
    db.add_word(first)
    try:
        db.execute("DELETE FROM book_answers")
        mine = lambda sheet: [i for i in sheet["items"] if i["answer"] == "appletree"]
        gap = book.sheet("gap", size=1000)
        item = mine(gap)[0] if mine(gap) else {}
        check("the gap comes from the card's own sentence",
              item.get("prompt") == "The ____ is tall.", str(item))
        check("the sentence's translation travels with the gap",
              item.get("sentence_uk") == "Яблуня висока.")
        check("an item knows its unit, to keep the answer under", item.get("unit") == 1)
        check("the sheet offers its own words as a bank", "appletree" in gap["bank"])
        clue = mine(book.sheet("clue", size=1000))
        check("the clue comes from the card's own definition",
              clue and clue[0]["prompt"] == "An ____ grows apples.", str(clue))
        check("a sheet is twenty at most", len(book.sheet("choose")["items"]) == 20)
        check("a pick-two sheet carries its options",
              all(len(i["options"]) >= 3 for i in book.sheet("pick2")["items"]))

        book.save_answer(1, "gap", item["id"], "appletree", "right")
        shown, counts = book.overview(), {}
        for kind in book.KINDS:
            counts[kind] = book._tally(book._all(kind))
        check("the first screen counts each kind as its own sheet does", shown["kinds"] == counts)
        tally = shown["kinds"]["gap"]
        check("the first screen counts the answer",
              tally["answered"] == 1 and tally["right"] == 1, str(tally))
        book.save_answer(1, "gap", item["id"], "appletre", "wrong")
        tally = book.overview()["kinds"]["gap"]
        check("answering again replaces the answer, it does not add one",
              tally["answered"] == 1 and tally["right"] == 0, str(tally))
        check("one row a drill item", db.query(
            "SELECT COUNT(*) n FROM book_answers WHERE item = ?", (item["id"],))[0]["n"] == 1)

        # what has not been seen comes first, then what was missed, then what was right
        stored = book.sheet("puzzle", size=1000)["items"]
        first, second = stored[0], stored[1]
        db.execute("DELETE FROM book_answers")
        book.save_answer(first["unit"], "puzzle", first["id"], "x", "right")
        book.save_answer(second["unit"], "puzzle", second["id"], "x", "wrong")
        order = [i["id"] for i in book.sheet("puzzle", size=1000)["items"]]
        check("a missed one comes after the ones never seen",
              order.index(second["id"]) == len(order) - 2, str(order[-3:]))
        check("one got right comes last", order[-1] == first["id"])
        check("a sheet starts blank even for one answered before",
              all(i["given"] is None for i in book.sheet("puzzle", size=1000)["items"]))

        failed = False
        try:
            book.save_answer(1, "crossword", "x1", "", "right")
        except ValueError:
            failed = True
        check("an unknown drill is refused", failed)
        failed = False
        try:
            book.save_answer(1, "gap", "x1", "", "maybe")
        except ValueError:
            failed = True
        check("an unknown verdict is refused", failed)
        failed = False
        try:
            book.save_answer(99, "gap", "x1", "", "right")
        except KeyError:
            failed = True
        check("an unknown unit is refused", failed)
    finally:
        db.execute("DELETE FROM book_answers")
        row = db.find_word("appletree")
        if row:
            db.delete_word(row["id"])

    # the words she keeps under a longer name are still found
    db.add_word(card("the appleseed", translation_uk="яблучне зерня"))
    try:
        check("a card kept under an article is found by its key",
              "appleseed" in book._cards(book._terms()))
    finally:
        row = db.find_word("the appleseed")
        if row:
            db.delete_word(row["id"])


def test_statistics_page():
    print("\nStatistics")
    import web
    from coach import book
    answer = web.progress()
    check("eight weeks of days, oldest first", len(answer["days"]) == 56
          and answer["days"][0]["day"] < answer["days"][-1]["day"])
    check("every day is there, even the empty ones",
          all({"day", "learned", "postponed", "warmup"} <= set(d) for d in answer["days"]))
    shape = answer["shape"]
    check("the levels add up to the vocabulary",
          sum(shape["levels"].values()) == db.query("SELECT COUNT(*) n FROM words")[0]["n"],
          f'{sum(shape["levels"].values())} vs {db.query("SELECT COUNT(*) n FROM words")[0]["n"]}')
    check("parts of speech are counted", isinstance(shape["parts"], dict))
    check("cards added are grouped by month",
          all(len(row["day"]) == 7 for row in shape["added"]), str(shape["added"][:2]))
    check("today's progress comes with it", "streak" in answer["today"])


def test_auth():
    print("\nPassword (COACH_TOKEN)")
    import importlib
    from http.server import ThreadingHTTPServer
    os.environ["COACH_TOKEN"] = "secret-pass"
    os.environ["COACH_OPEN"] = "0"
    import web
    from coach import book
    web = importlib.reload(web)
    web.db = db
    server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    def status_of(path, cookie=None):
        # Through http.client, because urllib follows the redirect itself and we
        # need to see the answer that carries Set-Cookie
        conn = http.client.HTTPConnection("127.0.0.1", port)
        conn.request("GET", path, headers={"Cookie": cookie} if cookie else {})
        response = conn.getresponse()
        body = response.read()
        conn.close()
        return response.status, body, response.headers

    code, body, _ = status_of("/")
    check("without the password the page is not served", code == 401, str(code))
    check("the login page is shown instead", b'name="token"' in body)
    code, _, _ = status_of("/api/stats")
    check("without the password the API is closed", code == 401, str(code))
    code, _, _ = status_of("/app.css")
    check("the login page's styles are reachable", code == 200, str(code))

    code, _, headers = status_of("/?token=wrong")
    check("a wrong password does not let you in", code == 401, str(code))

    code, _, headers = status_of("/?token=secret-pass")
    cookie = headers.get("Set-Cookie") or ""
    check("the right password redirects into the app", code == 303, str(code))
    check("the right password sets the cookie", "coach_token=secret-pass" in cookie, cookie)
    check("the cookie is out of reach of scripts", "HttpOnly" in cookie, cookie)

    code, body, _ = status_of("/", cookie="coach_token=secret-pass")
    check("with the cookie the page opens", code == 200 and b"English Coach" in body, str(code))
    code, _, _ = status_of("/api/stats", cookie="coach_token=secret-pass")
    check("with the cookie the API works", code == 200, str(code))

    server.shutdown()
    del os.environ["COACH_TOKEN"]
    importlib.reload(web)


def test_session_deck():
    print("\nOne evening's deck")
    for i in range(6):
        db.add_word(card(f"deck{i}", translation_uk="x",
                         examples=[{"en": "e", "uk": "е"}] if i % 2 else []))
    returning = db.find_word("deck5")["id"]
    db.execute("UPDATE words SET reps = 2 WHERE id = ?", (returning,))

    everything = db.due_words()
    check("without a limit the whole queue comes back", len(everything) >= 6, str(len(everything)))
    check("a card already on the ladder comes first", everything[0]["id"] == returning,
          everything[0]["term"])

    session = db.due_words(limit=4)
    check("a session is only as long as asked", len(session) == 4, str(len(session)))
    check("and starts with the same card", session[0]["id"] == returning)

    full = db.due_words(complete_only=True)
    check("short cards can be left out", all(w["examples"] for w in full), str(len(full)))
    check("and that really drops some", len(full) < len(everything))

    both = db.due_words(limit=2, complete_only=True)
    check("the two work together", len(both) == 2 and all(w["examples"] for w in both))

    check("short cards are counted", db.incomplete_count() >= 3, str(db.incomplete_count()))
    nxt = db.next_incomplete()
    check("the newest stub is offered first", nxt and not db.get_word(nxt["id"])["examples"],
          str(nxt))
    check("one that was already tried is skipped",
          db.next_incomplete({nxt["id"]})["id"] != nxt["id"])

    for i in range(6):
        if found := db.find_word(f"deck{i}"):
            db.delete_word(found["id"])


def test_import():
    print("\nReading an export back in")
    db.add_word(card("already here", translation_uk="вже є"))
    exported = {
        "app": "english-coach",
        "categories": ["Everyday", "Brand new category"],
        "collections": [{"id": 99, "name": "From the file"}],
        "words": [
            {"term": "greenfield", "translation": "з нуля", "level": "B2", "category": "Everyday",
             "examples": [{"en": "a greenfield project", "uk": "проєкт з нуля"}],
             "note": "my own note", "favorite": 1, "collections": [99]},
            {"term": "already here", "translation": "ЩОСЬ ІНШЕ"},
        ],
        "materials": [{"title": "Imported lesson", "source_type": "text",
                       "lesson": {"level": "B1", "items": [], "sections": [], "exercises": []}}],
    }
    counts = db.import_all(exported)
    check("new words are added", counts["words"] == 1, str(counts))
    check("the ones already here are counted, not changed", counts["skipped"] == 1, str(counts))
    check("an existing card keeps its own translation",
          db.find_word("already here")["translation"] == "вже є",
          db.find_word("already here")["translation"])
    added = db.find_word("greenfield")
    check("the card really arrived", bool(added))
    check("with its note", added["note"] == "my own note", added["note"])
    check("and its star", added["favorite"] == 1)
    with_collections = db.get_word(added["id"])
    check("collections come over by name", len(with_collections["collections"]) == 1,
          str(with_collections["collections"]))
    check("a new category is created", "Brand new category" in db.category_names())
    check("a lesson is brought in", counts["lessons"] == 1, str(counts))

    # Reading the same file twice must not double anything
    again = db.import_all(exported)
    check("a second read adds nothing", again["words"] == 0 and again["lessons"] == 0, str(again))
    check("and says so", again["skipped"] == 2, str(again))

    try:
        db.import_all({"nothing": "useful"})
        check("a file that is not an export is refused", False, "it was accepted")
    except ValueError as error:
        check("a file that is not an export is refused", "export" in str(error).lower())

    # A hand-edited file with odd shapes: the odd parts are passed over
    try:
        odd = db.import_all({"words": [{"term": "odd shapes", "collections": [[1], "x", None]}],
                             "collections": ["just a name", {"id": [1], "name": "Odd one"}],
                             "categories": "not a list", "materials": ["a string", None]})
        check("odd shapes in a file do not stop the import", odd["words"] == 1, str(odd))
    except Exception as error:
        check("odd shapes in a file do not stop the import", False, repr(error))
    if found := db.find_word("odd shapes"):
        db.delete_word(found["id"])
    for entry in db.list_collections():
        if entry["name"] == "Odd one":
            db.delete_collection(entry["id"])

    # Two devices adding the same word at once: the second is "already there"
    real_find = db.find_word
    db.add_word(card("race word"))
    db.find_word = lambda term: None          # as if the lookup ran before the first insert
    try:
        check("a duplicate that slips past the lookup is refused quietly",
              db.add_word(card("race word")) is None)
    except Exception as error:
        check("a duplicate that slips past the lookup is refused quietly", False, repr(error))
    finally:
        db.find_word = real_find
    db.delete_word(db.find_word("race word")["id"])

    db.delete_word(added["id"])
    db.delete_word(db.find_word("already here")["id"])


def test_warmup():
    print("\nThe morning warm-up")
    from coach import drills

    # Enough material of each kind to build a full sheet
    for term, pos, translation, examples in [
        ("insist on", "phrase", "наполягати на чомусь (insist on + -ing)", []),
        ("depend on", "phrase", "залежати від", []),
        ("wait for", "phrase", "чекати на", []),
        ("laugh at", "phrase", "сміятися з", []),
        ("get rid of", "phrase", "позбутися", []),
        ("make a decision", "phrase", "ухвалити рішення", []),
        ("take the sack", "phrase", "бути звільненим", []),
        ("a bunch of keys", "phrase", "зв'язка ключів", []),
        ("a sheet of glass", "phrase", "лист скла", []),
        ("a bar of chocolate", "phrase", "плитка шоколаду", []),
        ("a pair of gloves", "phrase", "пара рукавичок", []),
        ("belong to", "phrase", "належати комусь", []),
        ("apply for", "phrase", "подавати заявку на", []),
        ("rely on", "phrase", "покладатися на", []),
        ("agree with", "phrase", "погоджуватися з", []),
        ("object to", "phrase", "заперечувати проти", []),
        ("succeed at", "phrase", "мати успіх у", []),
        ("recover from", "phrase", "одужувати після", []),
        ("concentrate on", "phrase", "зосереджуватися на", []),
        ("switch to", "phrase", "перемикатися на", []),
        ("report to", "phrase", "звітувати перед", []),
        ("make a start", "phrase", "почати", []),
        ("take a break", "phrase", "зробити перерву", []),
        ("have a go", "phrase", "спробувати", []),
        ("give a hand", "phrase", "допомогти", []),
        ("keep an eye", "phrase", "наглядати", []),
        ("put an end", "phrase", "покласти край", []),
        ("deadline", "noun", "кінцевий термін",
         [{"en": "We moved the deadline to Friday.", "uk": "Ми перенесли термін на пʼятницю."}]),
        ("rollout", "noun", "розгортання",
         [{"en": "The rollout starts on Monday.", "uk": "Розгортання починається в понеділок."}]),
        ("flaky", "adjective", "нестабільний",
         [{"en": "That test is flaky.", "uk": "Цей тест нестабільний."}]),
        ("handover", "noun", "передача справ",
         [{"en": "The handover took an hour.", "uk": "Передача тривала годину."}]),
    ]:
        if not db.find_word(term):
            db.add_word(card(term, translation_uk=translation, examples=examples,
                             part_of_speech=pos))
    words = db.list_words()

    sheet = drills.build(words, "2026-03-04")
    check("a sheet is built", len(sheet) == drills.SIZE, str(len(sheet)))
    check("the same day gives the same sheet",
          [i["id"] for i in drills.build(words, "2026-03-04")] == [i["id"] for i in sheet])
    check("another day gives another one",
          [i["id"] for i in drills.build(words, "2026-03-05")] != [i["id"] for i in sheet])
    check("no card appears twice on one sheet",
          len({i["word_id"] for i in sheet}) == len(sheet))
    check("every exercise has an answer", all(i["answers"] and i["answers"][0] for i in sheet))
    check("the line is split around the gap, with no underscores drawn",
          all(("before" in i and "after" in i)
              and "_" not in i["before"] and "_" not in i["after"] for i in sheet),
          str([(i["before"], i["after"]) for i in sheet][:2]))
    check("only collocation exercises for now",
          {i["kind"] for i in sheet} <= {"preposition", "verb", "unit"},
          str({i["kind"] for i in sheet}))
    kinds = {i["kind"] for i in sheet}
    check("several kinds are mixed in", len(kinds) >= 3, str(kinds))
    order = list(drills.BUILDERS)
    blocks = [k for i, k in enumerate([i["kind"] for i in sheet])
              if i == 0 or k != [x["kind"] for x in sheet][i - 1]]
    check("each kind sits in one block",
          len(blocks) == len(set(blocks)), str(blocks))
    check("and the blocks follow a fixed order",
          [order.index(k) for k in blocks] == sorted(order.index(k) for k in blocks), str(blocks))
    check("exercises with a box have one",
          all(i["box"] for i in sheet if i["kind"] in ("verb", "unit")), "")

    # The clue must not contain the answer
    for item in drills.build(words, "2026-03-04"):
        for answer in item["answers"]:
            check(f"the clue hides the answer ({item['kind']})",
                  answer.lower() not in item["hint"].lower(), f"{item['hint']} / {answer}")
            break
        break
    insist = [i for i in drills._preposition_items(words) if i["term"] == "insist on"]
    check("a translation that spells the phrase out is masked",
          insist and "insist on" not in insist[0]["hint"], str(insist[:1]))

    # Answers are forgiving about shape, strict about the word
    check("case does not matter", drills.is_right("ON", ["on"]))
    check("spaces do not matter", drills.is_right("  for ", ["for"]))
    check("a full stop does not matter", drills.is_right("for.", ["for"]))
    check("a different word is wrong", drills.is_right("at", ["for"]) is False)
    check("an empty answer is wrong", drills.is_right("   ", ["for"]) is False)
    check("any of several right answers counts",
          drills.is_right("in general", ["on the whole", "in general"]))

    # A word with several cards sharing a meaning accepts all of them
    db.add_word(card("in general", translation_uk="загалом"))
    db.add_word(card("on the whole", translation_uk="загалом"))
    both = [i for i in drills._translation_items(db.list_words()) if i["before"] == "загалом"]
    check("cards that mean the same accept each other",
          both and len(both[0]["answers"]) >= 2, str(both[:1]))

    # Patterns with a hole of their own make nonsense gaps
    db.add_word(card("as ... as", translation_uk="такий, як"))
    check("a term with its own gap is left out",
          all("..." not in i["term"] for i in drills.build(db.list_words(), "2026-03-06")))

    # The sheet is stored for the day and remembers what was answered
    db.warmup_save("2026-03-04", sheet)
    stored = db.warmup_get("2026-03-04")
    check("the sheet is stored", len(stored["items"]) == len(sheet))
    db.warmup_answer("2026-03-04", sheet[0]["id"], "typed", True)
    db.warmup_answer("2026-03-04", sheet[1]["id"], "nope", False)
    db.warmup_answer("2026-03-04", sheet[2]["id"], "", False, shown=True)
    again = db.warmup_get("2026-03-04")
    check("answers are kept", len(again["answers"]) == 3, str(again["answers"]))
    check("looking the answer up is its own state",
          again["answers"][sheet[2]["id"]]["shown"] is True
          and again["answers"][sheet[2]["id"]]["right"] is False)
    check("right and wrong are told apart",
          again["answers"][sheet[0]["id"]]["right"] is True
          and again["answers"][sheet[1]["id"]]["right"] is False)
    history = db.warmup_history()
    check("the history counts the right ones",
          history and history[0]["right"] == 1 and history[0]["answered"] == 3, str(history[:1]))

    # A sheet kept from before the gap was split in two must still read
    old = [{"id": "preposition-1", "kind": "preposition", "prompt": "do the washing ______",
            "answers": ["up"], "hint": "мити посуд", "box": [], "word_id": 1,
            "term": "do the washing up"},
           {"id": "verb-2", "kind": "verb", "prompt": "______ rid of", "answers": ["get"],
            "hint": "позбутися", "box": ["get"], "word_id": 2, "term": "get rid of"}]
    fixed = drills.upgrade(old)
    check("an old sheet is split around its drawn gap",
          [(i["before"], i["after"]) for i in fixed]
          == [("do the washing", ""), ("", "rid of")], str(fixed))
    check("no underscores survive the repair",
          all("_" not in i["before"] + i["after"] and "prompt" not in i for i in fixed))
    check("the ids are untouched, so the answers still fit",
          [i["id"] for i in fixed] == [i["id"] for i in old])
    check("a sheet already in shape is left alone", drills.upgrade(sheet) is sheet)
    check("a prompt that never drew a gap becomes the whole clue",
          drills.upgrade([{"id": "translation-3", "kind": "translation", "prompt": "тим часом",
                           "answers": ["meanwhile"], "word_id": 3, "term": "meanwhile"}])
          [0]["before"] == "тим часом")
    check("a sheet with nothing to read is rebuilt instead",
          drills.upgrade([{"id": "x", "answers": ["up"]}]) is None)
    check("and so is one whose gap is the whole line",
          drills.upgrade([{"id": "x", "prompt": "______", "answers": ["up"]}]) is None)

    db.warmup_save("2026-03-07", old)
    db.warmup_answer("2026-03-07", "preposition-1", "up", True)
    db.warmup_set_items("2026-03-07", drills.upgrade(db.warmup_get("2026-03-07")["items"]))
    repaired = db.warmup_get("2026-03-07")
    check("repairing a stored sheet keeps the morning's answers",
          repaired["answers"].get("preposition-1", {}).get("right") is True
          and repaired["items"][0]["before"] == "do the washing", str(repaired["items"][0]))
    check("and counts the looked-up ones apart", history[0]["shown"] == 1, str(history[:1]))
    check("words used lately are remembered",
          sheet[0]["word_id"] in db.warmup_recent_words())
    check("a new sheet avoids them",
          len({i["word_id"] for i in drills.build(words, "2026-03-04",
                                                  db.warmup_recent_words())}
              & db.warmup_recent_words()) < len(sheet),
          "")

    # A second sheet on the same day is a different draw
    check("another sheet for the same day differs",
          [i["id"] for i in drills.build(words, "2026-03-04", seed_extra="again")]
          != [i["id"] for i in sheet])

    db.execute("DELETE FROM warmups WHERE day LIKE '2026-03-%'")


def test_offline_deck():
    """One file with the cards in it, for a phone with no server."""
    print("\nThe take-away deck")
    from coach import deck
    words = [{"term": "handover", "transcription": "/ˈhændəʊvə/", "part_of_speech": "noun",
              "translation": "передача справ", "definition": "passing work to someone else",
              "examples": [{"en": "a clean handover", "uk": "чиста передача"}],
              "family": [{"term": "hand over", "part_of_speech": "verb",
                          "translation_uk": "передавати"}],
              "synonyms": ["transfer"]}]
    page = deck.render(words, "Test deck").decode("utf-8")
    check("the cards are inside the file", "handover" in page and "передача справ" in page)
    check("so are the examples", "a clean handover" in page)
    check("related words are words, not objects", "[object Object]" not in page
          and "hand over" in page, "")
    check("a plain string synonym survives too", "transfer" in page)
    check("nothing is fetched from anywhere", "http://" not in page and "https://" not in page)
    check("it is one file", "<script" in page and "src=" not in page)

    # A term with markup in it must not break out of the data block
    nasty = deck.render([{"term": "</script><script>alert(1)</script>",
                          "translation": "x", "examples": []}]).decode("utf-8")
    check("markup in a card cannot end the script block",
          "</script><script>alert(1)" not in nasty, "")
    check("and the text is still carried", "alert(1)" in nasty)

    import web
    from coach import book
    check("an empty vocabulary still makes a page", b"<html" in deck.render([]))


def test_offline_queue():
    """The queue of changes made with no server, run as it is in the page."""
    print("\nThe offline queue")
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        print("  skip node is not installed")
        return
    page = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    queue = page[page.index("const QUEUE_KEY"):page.index("/* The error message.")]
    badge = page[page.index("function showOffline()"):page.index("window.addEventListener('online'")]
    script = """
const TIP_KNOWN = '/api/tips/known', store = {}, box = {dataset: {}, replaceChildren(...c) { this.kids = c; }};
const localStorage = {getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; }};
Object.defineProperty(globalThis, 'navigator', {value: {onLine: true}});
const $ = () => box, h = (tag, attrs, text) => ({attrs, text});
""" + queue + badge + """
let sent = [], answer;
globalThis.fetch = (path, o = {}) => {
  if (o.method !== 'POST') return Promise.resolve(new Response('{}'));
  sent.push(path + ' ' + o.body);
  return answer(path, JSON.parse(o.body));
};
const ok = async () => new Response('{"ok":true}'), down = async () => { throw new TypeError('down'); };
const status = (code) => async () => new Response('{}', {status: code});
const mark = (key, known) => api(TIP_KNOWN, {body: {key, known}});
const left = () => pending().map((c) => JSON.stringify(c.body));
const reset = () => { store[QUEUE_KEY] = '[]'; sent = []; setUnsaved(0); showOffline(); };
const out = {};
(async () => {
  answer = down; await mark('a', true);
  let drop; answer = () => new Promise((_, no) => { drop = () => no(new TypeError('late')); });
  const hanging = flushPending();
  answer = down; await mark('b', true);
  drop(); await hanging;
  out.addedMeanwhile = left();

  reset(); answer = down; await mark('a', true);
  answer = ok; const res = await mark('a', false);
  out.inOrder = [sent.slice(1), left(), !!res.queued];

  reset(); answer = down; await api('/api/review/5', {body: {learned: true}});
  answer = status(500); const kept = await api('/api/words/5', {body: {learned: false}});
  out.behindFailing = [left(), !!kept.queued];
  answer = ok; sent = []; await flushPending();
  out.thenBoth = [sent, left()];

  reset(); answer = down; await mark('a', true); await mark('b', true);
  answer = (path, body) => status(body.key === 'a' ? 500 : 200)();
  await flushPending();
  out.onlyFailingStays = left();

  reset(); answer = down; await mark('a', true);
  sent = []; answer = ok; await Promise.all([flushPending(), flushPending()]);
  out.sentOnce = sent.length;

  reset(); answer = down; await mark('gone', true);
  answer = status(404); await flushPending(); await api('/api/stats');
  out.refused = [left(), box.hidden, box.kids[0]];
  out.remembered = store[UNSAVED_KEY];
  box.kids[2].attrs.onclick();
  out.dismissed = [box.hidden, store[UNSAVED_KEY]];

  // The first text hangs, a second one is typed, then the first request fails
  reset(); let fail; const note = (text) => api('/api/words/7', {body: {note: text}});
  answer = () => new Promise((_, no) => { fail = () => no(new TypeError('late')); });
  const first = note('abc'); await new Promise((r) => setTimeout(r));
  answer = down; const second = note('abcdef'); await new Promise((r) => setTimeout(r));
  out.waitsItsTurn = sent.length;
  out.writtenDown = [left(), box.hidden];
  fail(); await Promise.all([first, second]);
  out.typedTwice = left();
  answer = ok; await flushPending();
  out.runningLeft = running.size;

  const back = () => api('/api/review/resume-all', {body: {}}).then(() => 'done', (e) => e.message);
  reset(); answer = down; await api('/api/review/5', {body: {postpone: true}});
  sent = []; answer = ok; out.resume = [await back(), sent];
  reset(); answer = down; await api('/api/review/5', {body: {postpone: true}});
  sent = []; answer = status(500); out.resumeRefused = [await back(), sent, left()];

  reset(); answer = ok; await note('kept'); out.saved = left();
  answer = status(404); out.refusedAtOnce = [await note('no').catch(() => 'refused'), left()];

  const remove = () => api('/api/words/9', {method: 'DELETE'}).then(() => 'done', (e) => e.message);
  reset(); answer = down; await mark('a', true); sent = [];
  let tries = 0; const real = globalThis.fetch;
  globalThis.fetch = (...a) => { tries++; return real(...a); };
  out.noConnection = [await remove(), tries];
  // Now with the change itself still hanging: one wait, not one after another
  reset(); tries = 0;
  answer = () => new Promise((_, no) => { fail = () => no(new TypeError('late')); });
  const star = mark('a', true); await new Promise((r) => setTimeout(r));
  const removing = remove(); fail(); await star;
  out.stillHanging = [await removing, tries];
  reset(); tries = 0;
  answer = (path) => (path === '/api/chat' ? ok() : new Promise((_, no) => { fail = () => no(new TypeError('late')); }));
  const slow = mark('a', true); await new Promise((r) => setTimeout(r));
  out.chat = await api('/api/chat', {body: {text: 'hi'}}); fail(); await slow;

  // Kept by the version of the page before this one: no id
  reset(); store[QUEUE_KEY] = JSON.stringify([{path: TIP_KNOWN, method: 'POST', body: {key: 'old', known: true}}]);
  answer = ok; await flushPending(); out.oldFormat = [sent.length, left()];
  console.log(JSON.stringify(out));
})();
"""
    run = subprocess.run([node, "-"], input=script, capture_output=True, text=True,
                         encoding="utf-8", timeout=30)
    check("the queue runs outside the page", run.returncode == 0, run.stderr[-600:])
    if run.returncode:
        return
    out = json.loads(run.stdout)
    a, b = '{"key":"a","known":true}', '{"key":"b","known":true}'
    check("a change made while the queue is going out is not lost", out["addedMeanwhile"] == [a, b], str(out))
    check("an older change to the same thing goes before a newer one", out["inOrder"]
          == [[f"/api/tips/known {a}", '/api/tips/known {"key":"a","known":false}'], [], False], str(out))
    check("and while it cannot go, the newer one waits behind it",
          out["behindFailing"] == [['{"learned":true}', '{"learned":false}'], True], str(out))
    check("then both go, in order", out["thenBoth"]
          == [['/api/review/5 {"learned":true}', '/api/words/5 {"learned":false}'], []], str(out))
    check("one failing change does not hold up the others", out["onlyFailingStays"] == [a], str(out))
    check("two runs at once send a change once", out["sentOnce"] == 1, str(out))
    check("a refused change is reported, and a later read does not wipe it",
          out["refused"][:2] == [[], False] and "could not be saved" in out["refused"][2], str(out))
    check("even after a reload", out["remembered"] == "1", str(out))
    check("until it is dismissed", out["dismissed"] == [True, "0"], str(out))
    check("a second edit waits for the one still on its way", out["waitsItsTurn"] == 1, str(out))
    check("both are written down before any answer, and not shown as waiting",
          out["writtenDown"] == [['{"note":"abc"}', '{"note":"abcdef"}'], True], str(out))
    check("a saved change is crossed out", out["saved"] == [], str(out))
    check("and so is one refused at once", out["refusedAtOnce"] == ["refused", []], str(out))
    check("with no connection a deletion is not tried after the queue",
          "needs the app" in out["noConnection"][0] and out["noConnection"][1] == 1, str(out))
    check("nor after a change that was still hanging",
          "needs the app" in out["stillHanging"][0] and out["stillHanging"][1] == 1, str(out))
    check("a chat message does not wait for cards", out["chat"] == {"ok": True}, str(out))
    check("a change kept by the earlier page still goes out", out["oldFormat"] == [1, []], str(out))
    check("so the newer text is the last to be saved",
          out["typedTwice"] == ['{"note":"abc"}', '{"note":"abcdef"}'], str(out))
    check("and nothing is left waiting for a finished one", out["runningLeft"] == 0, str(out))
    later = '/api/review/5 {"postpone":true}'
    check("“Later” goes before “Bring them back”", out["resume"]
          == ["done", [later, "/api/review/resume-all {}"]], str(out))
    check("and while it cannot go, nothing is brought back", "still waiting" in out["resumeRefused"][0]
          and out["resumeRefused"][1:] == [[later], ['{"postpone":true}']], str(out))


def test_filler():
    """The background job that fills out short cards, with the model stubbed."""
    print("\nFilling out short cards")
    from coach import filler as module
    built = []

    def fake_card(term, hint=""):
        built.append(term)
        if term == "impossible":
            raise module.LlmError("the model returned nothing")
        return {"term": term, "transcription": "/x/", "part_of_speech": "noun",
                "forms": "", "translation_uk": "x", "definition_en": "x",
                "level": "B1", "category": "Other",
                "examples": [{"en": "an example", "uk": "приклад"}],
                "family": [], "synonyms": []}

    real_card, real_pause = module.build_card, module.PAUSE
    module.build_card, module.PAUSE = fake_card, 0.01
    try:
        for term in ("stub one", "stub two", "impossible"):
            db.add_word(card(term, translation_uk="x", examples=[]))
        before = db.incomplete_count()
        check("the stubs are counted", before >= 3, str(before))

        job = module.Filler()
        check("it starts", job.start() is True)
        check("it refuses to start twice", job.start() is False)
        for _ in range(100):
            if not job.running:
                break
            time.sleep(0.1)
        check("it finished on its own", job.running is False,
              f"{job.done} done, {job.failed} failed, {job.message}, left {db.incomplete_count()}")
        check("every stub was tried", set(built) >= {"stub one", "stub two", "impossible"}, str(built))
        check("the ones it could build are filled in",
              bool(db.find_word("stub one")["examples"]), str(db.find_word("stub one")["examples"]))
        check("the one it could not is counted apart", job.failed == 1, str(job.state()))
        check("and is not retried for ever", built.count("impossible") == 1, str(built))
        check("only the one it could not build is left", db.incomplete_count() == 1,
              str(db.incomplete_count()))

        # Stop has to be felt even mid-sleep
        db.add_word(card("stub three", translation_uk="x", examples=[]))
        module.PAUSE = 30
        job2 = module.Filler()
        job2.start()
        time.sleep(0.5)
        job2.stop()
        for _ in range(40):
            if not job2.running:
                break
            time.sleep(0.1)
        check("Stop is obeyed without waiting out the pause", job2.running is False)
        check("and says so", "Stopped" in job2.state()["message"], job2.state()["message"])

        # Stop then Start while a request is still out: the old run must not
        # wake up and go on beside the new one
        callers, release, entered = [], threading.Event(), threading.Event()

        def slow_card(term, hint=""):
            callers.append(threading.get_ident())
            entered.set()
            release.wait(5)
            return fake_card(term, hint)

        db.add_word(card("stub four", translation_uk="x", examples=[]))
        db.add_word(card("stub five", translation_uk="x", examples=[]))
        module.build_card, module.PAUSE = slow_card, 0.01
        job3 = module.Filler()
        job3.start()
        entered.wait(5)
        job3.stop()
        check("Start right after Stop is accepted", job3.start() is True)
        release.set()
        for _ in range(100):
            if not job3.running:
                break
            time.sleep(0.1)
        check("the stopped run does not carry on beside the new one",
              len(callers) >= 2 and callers.count(callers[0]) == 1, str(callers))
        check("and the new run finishes", job3.running is False, str(job3.state()))

        # The daily limit, said in the words _gemini_generate uses when every
        # model is out of requests. Those words name neither "limit" nor
        # "quota": the filler must know it by its type and stop for the day,
        # not take it for one bad card and go on through all of them.
        from coach.llm import GIVE_UP, QuotaError
        for n in range(6):
            db.add_word(card(f"stub quota {n}", translation_uk="x", examples=[]))
        asked = []

        def spent(term, hint=""):
            asked.append(term)
            raise QuotaError(GIVE_UP["spent"])

        real_wait = module.QUOTA_WAIT
        module.build_card, module.PAUSE, module.QUOTA_WAIT = spent, 0.01, 0.01
        try:
            job4 = module.Filler()
            job4.start()
            for _ in range(100):
                if not job4.running:
                    break
                time.sleep(0.1)
        finally:
            module.QUOTA_WAIT = real_wait
        state = job4.state()
        check("a used-up limit stops the filler", job4.running is False, str(state))
        check("and says it is the daily limit", "daily limit" in state["message"], state["message"])
        check("no card is marked as one it could not build", job4.failed == 0, str(state))
        check("it does not go on through every card",
              len(asked) == module.QUOTA_GIVE_UP, str(asked))
    finally:
        module.build_card, module.PAUSE = real_card, real_pause
        for term in ("stub one", "stub two", "impossible", "stub three", "stub four", "stub five",
                     *(f"stub quota {n}" for n in range(6))):
            if found := db.find_word(term):
                db.delete_word(found["id"])


def test_one_list_of_levels():
    print("\nLevels, indexes and error texts")
    from coach import tools as toolkit
    from coach.tutor import LEVELS
    check("the assistant and the app share one list", toolkit.LEVELS is LEVELS)
    check("C2 is in it", "C2" in LEVELS, str(LEVELS))

    toolkit.db = db
    workspace = toolkit.Workspace(); workspace.writes_allowed = True
    by_name = {t.__name__: t for t in toolkit.build_tools(workspace)}
    word_id = db.add_word(card("notwithstanding", translation_uk="попри"))
    check("the assistant can set C2", by_name["set_level"]("notwithstanding", "C2")["ok"])
    import web
    from coach import book
    check("and the app accepts the same level afterwards",
          web.word_update(word_id, {"level": "C2"})["word"]["level"] == "C2")
    check("a level nobody uses is still refused",
          by_name["set_level"]("notwithstanding", "D9")["ok"] is False)
    db.delete_word(word_id)

    # Indexes that are not numbers used to end in a 500
    material_id = db.add_material("Index test", "text", "", "",
                                  {"items": [{"term": "alpha"}, {"term": "beta"}],
                                   "sections": [], "exercises": []})
    out = web.material_add_words({"material_id": material_id, "indexes": ["0", None, 1, 99, True]})
    check("only whole numbers in range are used", out["added"] == 1, str(out))
    try:
        web.material_add_words({"material_id": material_id, "indexes": "0"})
        check("a non-list gives a clear error", False, "nothing was raised")
    except web.ApiError as error:
        check("a non-list gives a clear error", error.status == 400, str(error))
    db.delete_word(db.find_word("beta")["id"])
    db.delete_material(material_id)

    # An unrecognised model error must not carry its own text to the browser
    from coach import llm
    message = llm._friendly(RuntimeError("file \"C:/Users/secret/app.py\", line 12: boom"))
    check("the raw error text stays in the terminal", "C:/Users" not in message, message)
    check("and the person is told where to look", "terminal" in message.lower(), message)
    check("a known error still speaks plainly",
          "limit" in llm._friendly(RuntimeError("429 RESOURCE_EXHAUSTED")).lower())
    check("a used-up limit becomes a QuotaError",
          isinstance(llm._wrap(RuntimeError("429 RESOURCE_EXHAUSTED")), llm.QuotaError))
    check("any other error does not",
          not isinstance(llm._wrap(RuntimeError("503 UNAVAILABLE")), llm.QuotaError))

    # A request the service accepts but never answers must not hang the card:
    # it times out, and the next model is asked at once, without the busy pauses
    asked = []

    class Model:
        def __init__(self, name):
            self.name, self.supported_actions = name, ["generateContent"]

    class Models:
        def generate_content(self, model, contents, config):
            asked.append(model)
            if model == "gemini-2.5-flash":
                raise RuntimeError("The read operation timed out")
            return "answer"

        def list(self):
            return [Model("gemini-2.5-flash"), Model("gemini-2.0-flash")]

    class Client:
        models = Models()

    saved = (llm._gemini_client, llm.model_name, llm.time.sleep, dict(llm._resolved))
    slept = []
    llm._gemini_client, llm.model_name = (lambda: Client()), (lambda: "gemini-2.5-flash")
    llm.time.sleep = slept.append
    try:
        answer = llm._gemini_generate("hi", None)
        check("a timed-out request moves on to another model",
              answer == "answer" and asked == ["gemini-2.5-flash", "gemini-2.0-flash"], str(asked))
        check("without waiting first", slept == [], str(slept))
    finally:
        llm._gemini_client, llm.model_name, llm.time.sleep = saved[:3]
        llm._resolved.clear(); llm._resolved.update(saved[3])
    # A model out of its free requests hands over to one that still has some
    asked.clear()
    def out_of_requests(self, model, contents, config):
        asked.append(model)
        if model == "gemini-2.5-flash":
            raise RuntimeError("429 RESOURCE_EXHAUSTED quota")
        return "answer"
    Models.generate_content = out_of_requests
    llm._gemini_client, llm.model_name = (lambda: Client()), (lambda: "gemini-2.5-flash")
    try:
        answer = llm._gemini_generate("hi", None)
        check("a model out of free requests hands over to another",
              answer == "answer" and asked == ["gemini-2.5-flash", "gemini-2.0-flash"], str(asked))
    finally:
        llm._gemini_client, llm.model_name = saved[:2]
        llm._resolved.clear(); llm._resolved.update(saved[3])
    # When no model can answer, the message says why, not "model not available"
    def nobody(self, model, contents, config):
        raise RuntimeError("429 RESOURCE_EXHAUSTED quota" if model == "gemini-2.5-flash"
                           else "404 NOT_FOUND")
    Models.generate_content = nobody
    llm._gemini_client, llm.model_name = (lambda: Client()), (lambda: "gemini-2.5-flash")
    try:
        llm._gemini_generate("hi", None)
        check("with every model refusing, the request fails", False, "it answered")
    except llm.LlmError as error:
        check("and the message names the real reason", "out of free requests" in str(error), str(error))
        check("and it is a QuotaError, so the filler stops", isinstance(error, llm.QuotaError),
              type(error).__name__)
    finally:
        llm._gemini_client, llm.model_name = saved[:2]
        llm._resolved.clear(); llm._resolved.update(saved[3])
    message = llm._friendly(RuntimeError("The read operation timed out"))
    check("a timeout is called a timeout, not a lost connection",
          "did not answer" in message and "internet" not in message, message)
    # The limits come from .env, so what is checked is how they are read,
    # not the values on this machine
    import os
    saved_env = {n: os.environ.get(n) for n in ("COACH_TIMEOUT", "COACH_LESSON_TIMEOUT")}
    try:
        for n in saved_env:
            os.environ.pop(n, None)
        check("with nothing in .env a request waits a minute", llm._seconds("COACH_TIMEOUT", 60) == 60)
        check("and a lesson five", llm._seconds("COACH_LESSON_TIMEOUT", 300) == 300)
        os.environ["COACH_TIMEOUT"] = "45"
        check("a number in .env is used", llm._seconds("COACH_TIMEOUT", 60) == 45)
        os.environ["COACH_TIMEOUT"] = "3"
        check("too small a limit is raised to ten seconds", llm._seconds("COACH_TIMEOUT", 60) == 10)
        os.environ["COACH_TIMEOUT"] = "sixty"
        check("a mistyped time limit falls back to the default",
              llm._seconds("COACH_TIMEOUT", 60) == 60)
    finally:
        for n, v in saved_env.items():
            if v is None:
                os.environ.pop(n, None)
            else:
                os.environ[n] = v

    # A lesson is sent with its own, longer limit; a card with the usual one
    sent = []

    class JsonModels:
        def generate_content(self, model, contents, config):
            sent.append(config.http_options.timeout)
            class Reply:
                text = '{"ok": true}'
            return Reply()

    class JsonClient:
        models = JsonModels()

    saved = (llm._gemini_client, llm.model_name, llm.provider)
    llm._gemini_client, llm.model_name, llm.provider = (
        (lambda: JsonClient()), (lambda: "gemini-2.5-flash"), (lambda: "gemini"))
    try:
        llm.generate_json("s", [{"text": "x"}], {"type": "object"}, long=True)
        llm.generate_json("s", [{"text": "x"}], {"type": "object"}, max_tokens=3000)
        check("a lesson request carries the lesson time limit",
              sent == [llm.LESSON_TIMEOUT * 1000, llm.TIMEOUT * 1000], str(sent))
    finally:
        llm._gemini_client, llm.model_name, llm.provider = saved

    # A long request that timed out is not sent again to another model,
    # and a request goes through at most MAX_MODELS models, listing them once
    class Many:
        def __init__(self, fail):
            self.fail, self.asked, self.listed = fail, [], 0

        def generate_content(self, model, contents, config):
            self.asked.append(model)
            raise RuntimeError(self.fail)

        def list(self):
            self.listed += 1
            return [Model(f"gemini-2.{n}-flash") for n in range(9, 0, -1)]

    saved = (llm._gemini_client, llm.model_name, dict(llm._resolved), llm.TIMEOUT)
    # Equal limits in .env must not make a lesson look like a short request
    llm.TIMEOUT = llm.LESSON_TIMEOUT
    try:
        many = Many("The read operation timed out")
        llm._gemini_client = lambda: type("C", (), {"models": many})()
        llm.model_name = lambda: "gemini-2.9-flash"
        try:
            llm._gemini_generate("hi", None, long=True)
            check("a timed-out lesson fails", False, "it answered")
        except llm.LlmError as error:
            check("a timed-out lesson is not sent to another model, even with equal limits",
                  many.asked == ["gemini-2.9-flash"], str(many.asked))
            check("and the message names its own limit",
                  str(llm.LESSON_TIMEOUT) in str(error), str(error))

        many = Many("429 RESOURCE_EXHAUSTED quota")
        llm._gemini_client = lambda: type("C", (), {"models": many})()
        try:
            llm._gemini_generate("hi", None)
            check("every model out of requests fails", False, "it answered")
        except llm.QuotaError:
            check("no more than MAX_MODELS models are asked",
                  len(many.asked) == llm.MAX_MODELS, str(many.asked))
            check("the model list is fetched once per request", many.listed == 1, str(many.listed))
    finally:
        llm._gemini_client, llm.model_name = saved[:2]
        llm._resolved.clear(); llm._resolved.update(saved[2])
        llm.TIMEOUT = saved[3]


def test_other_sites():
    """A page on another address must not be able to change anything here."""
    print("\nRequests from other pages")
    import importlib
    from http.server import ThreadingHTTPServer
    os.environ["COACH_OPEN"] = "0"
    import web
    from coach import book
    web = importlib.reload(web)
    web.db = db
    server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host = f"127.0.0.1:{port}"

    def send(method, path, headers=None, body=b"{}"):
        conn = http.client.HTTPConnection("127.0.0.1", port)
        head = {"Content-Type": "application/json", **(headers or {})}
        conn.request(method, path, body=body, headers=head)
        response = conn.getresponse()
        text = response.read()
        conn.close()
        return response.status, text

    # The real page: same origin, and the browser says so
    code, _ = send("POST", "/api/assistant/confirm",
                   {"Origin": f"http://{host}", "Sec-Fetch-Site": "same-origin"})
    check("the app's own page may write", code == 200, str(code))

    # Another local site — another port is another origin, however close it looks
    code, text = send("POST", "/api/assistant/confirm", {"Origin": "http://127.0.0.1:9999"})
    check("a page on another port is refused", code == 403, f"{code} {text[:60]}")
    code, _ = send("POST", "/api/assistant/confirm",
                   {"Origin": f"http://{host}", "Sec-Fetch-Site": "cross-site"})
    check("a cross-site request is refused even with our own Origin", code == 403, str(code))
    code, _ = send("DELETE", "/api/words/999999", {"Origin": "http://evil.example"})
    check("deleting from another site is refused", code == 403, str(code))

    # Tools without a browser keep working: there is no other site involved
    code, _ = send("POST", "/api/assistant/confirm")
    check("curl and scripts still work", code == 200, str(code))

    # A name nobody expects: how a website gets the browser to talk to this app
    code, _ = send("GET", "/api/stats", {"Host": "coach.evil.example"}, body=b"")
    check("an unexpected address is refused", code == 403, str(code))
    code, _ = send("GET", "/api/stats", {"Host": "laptop.tail1234.ts.net"}, body=b"")
    check("a Tailscale address is fine", code == 200, str(code))
    code, _ = send("GET", "/api/stats", {"Host": "localhost:8000"}, body=b"")
    check("localhost is fine", code == 200, str(code))

    os.environ["COACH_HOSTS"] = "my-pc.home"
    web = importlib.reload(web)
    web.db = db
    server2 = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    port2 = server2.server_address[1]
    threading.Thread(target=server2.serve_forever, daemon=True).start()
    conn = http.client.HTTPConnection("127.0.0.1", port2)
    conn.request("GET", "/api/stats", headers={"Host": "my-pc.home"})
    check("a name added in .env is accepted", conn.getresponse().status == 200)
    conn.close()
    server2.shutdown()
    del os.environ["COACH_HOSTS"]
    server.shutdown()
    importlib.reload(web)


def main():
    print(f"Temporary database: {SANDBOX}")
    try:
        test_seed_empty()
        test_seed_deleted()
        test_seed_edited()
        test_seed_old_name()
        test_seed_existing()
        test_seed_refusals()
        test_db()
        test_review()
        test_progress()
        test_undo()
        test_tools()
        test_agent_plan_and_memory()
        test_agent_verify()
        test_assistant_session()
        test_collections()
        test_backup_export()
        test_quiz()
        test_one_connection()
        test_cards_open_lazily()
        test_api()
        test_session_deck()
        test_warmup()
        test_offline_deck()
        test_offline_queue()
        test_filler()
        test_import()
        test_one_list_of_levels()
        test_alphabet_ignores_articles()
        test_vocabulary_letters()
        test_irregular_verbs()
        test_tips()
        test_book_exercises()
        test_statistics_page()
        test_auth()
        test_other_sites()
    finally:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    print(f"\nPassed {passed}, failed {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
