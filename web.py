"""English Coach — the admin panel in a browser. Run it with: python web.py"""

import base64
import functools
import gzip
import ipaddress
import json
import os
import re
import secrets
import socket
import threading
import time
import traceback
import webbrowser
from datetime import date
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from dotenv import load_dotenv

load_dotenv()

from coach import db  # noqa: E402
from coach.agent import EnglishCoach  # noqa: E402
from coach.assistant import Assistant  # noqa: E402
from coach.filler import filler  # noqa: E402
from coach.llm import LlmError  # noqa: E402
from coach import deck  # noqa: E402
from coach import drills  # noqa: E402
from coach import book  # noqa: E402
from coach import irregular  # noqa: E402
from coach import tips  # noqa: E402
from coach.quiz import build_quiz  # noqa: E402
from coach.tutor import LEVELS, build_card, build_lesson, categories, detect_kind  # noqa: E402

# 127.0.0.1 — this computer only. 0.0.0.0 — your other devices over Tailscale too.
HOST = (os.getenv("COACH_HOST") or "127.0.0.1").strip()
PORT = int((os.getenv("COACH_PORT") or "8000").strip())
WEB = Path(__file__).parent / "web"
PAGE = WEB / "index.html"
# Files needed for offline use. They are served from the root because a service
# worker only controls pages at or below its own path.
STATIC = {"/sw.js": "application/javascript; charset=utf-8",
          "/manifest.json": "application/manifest+json; charset=utf-8",
          "/app.js": "application/javascript; charset=utf-8",
          "/app.css": "text/css; charset=utf-8"}
# The two typefaces live next to the app, so it looks the same offline
FONTS = WEB / "fonts"
FONT_NAME = re.compile(r"/fonts/([a-z0-9-]+\.woff2)")
MAX_FILES = 8
# base64 inflates files by about a third, so 10 MB of attachments needs
# roughly 14 MB of request body.
MAX_UPLOAD_MB = 10
MAX_BODY = int(MAX_UPLOAD_MB * 1.4) * 1024 * 1024
# Open the browser on start (COACH_OPEN=0 — do not)
OPEN_BROWSER = (os.getenv("COACH_OPEN") or "1").strip() not in ("0", "no", "false")
# An optional password. While the app lives only inside Tailscale it is not
# needed; the moment the address reaches anyone else, this is the only lock.
TOKEN = (os.getenv("COACH_TOKEN") or "").strip()
COOKIE_NAME = "coach_token"
# Names this app answers to, besides this machine's own and anything on
# Tailscale. Add your own with COACH_HOSTS=name1,name2 if you reach it some
# other way; a name nobody expects is how a website makes your browser talk to
# a server on your own computer.
ALLOWED_HOSTS = {h.strip().lower() for h in (os.getenv("COACH_HOSTS") or "").split(",") if h.strip()}
HOST_SUFFIXES = (".ts.net", ".local", ".localhost", ".internal")
# Only what the browser needs to draw the login page itself goes through unlocked
OPEN_PATHS = ("/manifest.json", "/app.css", "/sw.js")
# Card fields that can be edited by hand, and the length limit of each
WORD_TEXT_FIELDS = {"transcription": 120, "part_of_speech": 60, "forms": 300,
                    "translation": 600, "definition": 600}

coach: EnglishCoach | None = None
chat_lock = threading.Lock()
# The assistant keeps its own conversation and its own lock: it can change
# the vocabulary, so two requests must never run its tools at the same time.
assistant: Assistant | None = None
assistant_lock = threading.Lock()

# The shell is cached by the service worker, not by the browser: otherwise a
# phone would keep showing the old file long after an interface change.
NO_CACHE = {"Cache-Control": "no-cache"}
SHELL_FILES = ("index.html", "app.js", "app.css")


def build_stamp() -> str:
    """The shell's build stamp — the newest change date of its files. The page
    puts it into the /sw.js address, so the worker updates itself."""
    times = [int((WEB / name).stat().st_mtime) for name in SHELL_FILES if (WEB / name).is_file()]
    return str(max(times)) if times else "dev"


def page_bytes() -> bytes:
    return PAGE.read_bytes().replace(b'data-build="dev"', f'data-build="{build_stamp()}"'.encode())


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _body(raw: bytes) -> dict:
    """The request body as an object. Every handler reads it with .get, so a
    list or a bare string is refused here instead of ending in a 500."""
    data = json.loads(raw or b"{}")
    if not isinstance(data, dict):
        raise ApiError(400, "The request body must be a JSON object")
    return data


# ---------- API handlers ----------

def chat_start(_):
    global coach
    with chat_lock:
        coach = EnglishCoach()
        return {"reply": coach.start()}


def chat_send(data):
    global coach
    text = str(data.get("text", "")).strip()
    if not text:
        raise ApiError(400, "Empty message")
    with chat_lock:
        if coach is None:
            coach = EnglishCoach()
        return {"reply": coach.reply(text)}


def assistant_send(data):
    """One message to the assistant. It may read the vocabulary freely, but
    writes only after /api/assistant/confirm."""
    global assistant
    text = str(data.get("text", "")).strip()
    if not text:
        raise ApiError(400, "Empty message")
    with assistant_lock:
        if assistant is None:
            assistant = Assistant()
        return assistant.reply(text)


def assistant_confirm(_=None):
    """Unlock the write tools for the rest of this conversation."""
    global assistant
    with assistant_lock:
        if assistant is None:
            assistant = Assistant()
        assistant.confirm()
        return {"ok": True, "writes_allowed": True}


def assistant_state(_=None):
    """What the tab needs on open: the plan, the standing rules, the lock.
    All three live in the database, so a reload does not lose an unfinished job."""
    with assistant_lock:
        return {"plan": db.plan_progress(), "notes": db.notes_list(),
                "writes_allowed": bool(assistant and assistant.workspace.writes_allowed)}


def assistant_plan_clear(_=None):
    """Drop an unfinished plan the person no longer wants."""
    with assistant_lock:
        token = db.plan_drop()
        return {"ok": True, "plan": db.plan_progress(), "undo": token}


def assistant_reset(_=None):
    """Forget the conversation and lock writing again."""
    global assistant
    with assistant_lock:
        assistant = Assistant()
        return {"ok": True}


def material_create(data):
    text = str(data.get("text", "")).strip()
    files = [f for f in (data.get("files") or []) if isinstance(f, dict) and f.get("data")]
    if len(files) > MAX_FILES:
        raise ApiError(400, f"Too many files: {MAX_FILES} at most")
    if not text and not files:
        raise ApiError(400, "Add some text or a file")
    kinds = [detect_kind(f) for f in files]
    kind = "text" if not files else kinds[0] if len(files) == 1 else "files"
    lesson = build_lesson(text=text, files=files, max_items=10 if len(files) < 2 else 15)

    # If the material did not make a full lesson, just add its words to the vocabulary
    if not lesson["sections"] and not lesson["exercises"]:
        added, skipped = [], []
        for item in lesson["items"]:
            (added if db.add_word(item) else skipped).append(item["term"])
        return {"kind": "words", "added": added, "skipped": skipped}

    names = []
    for index, file in enumerate(files):
        name = re.sub(r"[^\w.\-]+", "_", file.get("name") or "file")
        (db.UPLOADS / f"{int(time.time())}_{index}_{name}").write_bytes(base64.b64decode(file["data"]))
        names.append(name)
    title = str(data.get("title", "")).strip() or lesson["title"]
    material_id = db.add_material(title, kind, text, ", ".join(names), lesson)
    return {"kind": "lesson", "material": db.get_material(material_id)}


def category_list(_=None):
    return {"categories": db.list_categories(), "fallback": db.FALLBACK_CATEGORY}


def _category_name(data) -> str:
    name = " ".join(str(data.get("name", "")).split())[:40]
    if not name:
        raise ApiError(400, "Enter a category name")
    return name


def category_create(data):
    name = _category_name(data)
    if db.query("SELECT 1 FROM categories WHERE name = ? COLLATE NOCASE", (name,)):
        raise ApiError(409, f"Category “{name}” already exists")
    db.add_category(name)
    return category_list()


def category_rename(category_id, data):
    name = _category_name(data)
    clash = db.query("SELECT id FROM categories WHERE name = ? COLLATE NOCASE", (name,))
    if clash and clash[0]["id"] != category_id:
        raise ApiError(409, f"Category “{name}” already exists")
    if not db.rename_category(category_id, name):
        raise ApiError(404, "Category not found")
    return category_list()


def category_delete(category_id):
    token = db.delete_category(category_id)
    if not token:
        raise ApiError(400, f"“{db.FALLBACK_CATEGORY}” cannot be deleted")
    return {**category_list(), "undo": token}


# ---------- Collections ----------

def collection_list(_=None):
    return {"collections": db.list_collections()}


def collection_create(data):
    name = " ".join(str(data.get("name", "")).split())[:40]
    if not name:
        raise ApiError(400, "Enter a collection name")
    if db.query("SELECT 1 FROM collections WHERE name = ? COLLATE NOCASE", (name,)):
        raise ApiError(409, f"Collection “{name}” already exists")
    created = db.add_collection(name)
    return {"collections": db.list_collections(), "created": created}


def collection_rename(collection_id, data):
    name = " ".join(str(data.get("name", "")).split())[:40]
    if not name:
        raise ApiError(400, "Enter a collection name")
    clash = db.query("SELECT id FROM collections WHERE name = ? COLLATE NOCASE", (name,))
    if clash and clash[0]["id"] != collection_id:
        raise ApiError(409, f"Collection “{name}” already exists")
    if not db.rename_collection(collection_id, name):
        raise ApiError(404, "Collection not found")
    return collection_list()


def collection_delete(collection_id):
    token = db.delete_collection(collection_id)
    if not token:
        raise ApiError(404, "Collection not found")
    return {**collection_list(), "undo": token}


def word_collection(word_id, data):
    try:
        collection_id = int(data.get("collection_id", 0))
    except (TypeError, ValueError):
        raise ApiError(400, "Unknown collection") from None
    if not db.set_word_collection(word_id, collection_id, bool(data.get("on"))):
        raise ApiError(404, "Word or collection not found")
    return {"ok": True}


def material_update(material_id, data):
    changed = False
    if "level" in data:
        if data["level"] not in LEVELS:
            raise ApiError(400, "Unknown level")
        if not db.set_material_level(material_id, data["level"]):
            raise ApiError(404, "Material not found")
        changed = True
    if "notes" in data:
        if not db.set_material_notes(material_id, str(data["notes"])[:5000]):
            raise ApiError(404, "Material not found")
        changed = True
    if not changed:
        raise ApiError(400, "Nothing to update")
    return {"ok": True}


def word_enrich(word_id, _=None):
    """Fill out a short card: transcription, examples, and the lists of related
    words and synonyms. The lists stay lists of words: no card is made from them."""
    rows = db.query("SELECT term FROM words WHERE id = ?", (word_id,))
    if not rows:
        raise ApiError(404, "Word not found")
    item = build_card(rows[0]["term"])
    if not item:
        raise ApiError(500, "Could not complete the card")
    db.complete_word(word_id, item)
    return {"ok": True, "word": db.get_word(word_id)}


def example_add(word_id, data):
    en = " ".join(str(data.get("en", "")).split())[:300]
    uk = " ".join(str(data.get("uk", "")).split())[:300]
    if not en:
        raise ApiError(400, "Enter an example sentence in English")
    examples = db.add_example(word_id, en, uk)
    if examples is None:
        raise ApiError(404, "Word not found")
    return {"examples": examples}


def example_delete(word_id, index):
    examples = db.delete_example(word_id, index)
    if examples is None:
        raise ApiError(404, "Example not found")
    return {"examples": examples}


def material_add_words(data):
    material = db.get_material(int(data.get("material_id", 0)))
    if not material:
        raise ApiError(404, "Material not found")
    items = material["lesson"]["items"]
    indexes = data.get("indexes")
    if indexes is None:
        chosen = items
    else:
        if not isinstance(indexes, list):
            raise ApiError(400, "indexes must be a list of numbers")
        # Anything that is not a whole number in range is dropped rather than
        # thrown at the list, which used to end in a 500
        wanted = [i for i in indexes if isinstance(i, int) and not isinstance(i, bool)
                  and 0 <= i < len(items)]
        chosen = [items[i] for i in wanted]
    added = sum(1 for item in chosen if db.add_word(item, material["id"]))
    return {"added": added, "skipped": len(chosen) - added}


def word_create(data):
    term = str(data.get("term", "")).strip()
    if not term:
        raise ApiError(400, "Enter a word or phrase")
    # If the word is already there, ask the model nothing and show the existing card
    existing = db.find_word(term)
    if existing:
        return {"ok": True, "term": existing["term"], "existed": True}
    item = build_card(term, str(data.get("hint", "")).strip())
    if not item:
        raise ApiError(500, "Could not create the card")
    existing = db.find_word(item["term"])
    if existing:
        return {"ok": True, "term": existing["term"], "existed": True}
    db.add_word(item)
    return {"ok": True, "term": item["term"], "existed": False}


def word_update(word_id, data):
    if not db.query("SELECT 1 FROM words WHERE id = ?", (word_id,)):
        raise ApiError(404, "Word not found")
    # The term itself can be renamed: it decides both the lookup and the letter
    # the card sits under in the vocabulary. The other fields are left alone.
    if "term" in data:
        term = str(data["term"]).strip()[:300]
        if not term:
            raise ApiError(400, "The word cannot be empty")
        other = db.find_word(term)
        if other and other["id"] != word_id:
            raise ApiError(409, f"“{other['term']}” is already in your vocabulary")
        db.rename_word(word_id, term)
    if data.get("category") in categories():
        db.execute("UPDATE words SET category = ? WHERE id = ?", (data["category"], word_id))
    if data.get("level") in LEVELS:
        db.execute("UPDATE words SET level = ? WHERE id = ?", (data["level"], word_id))
    if "note" in data:
        db.execute("UPDATE words SET note = ? WHERE id = ?", (str(data["note"])[:2000], word_id))
    if "learned" in data:
        db.set_learned(word_id, bool(data["learned"]))
        db.log_activity("learned" if data["learned"] else "resumed", word_id)
    if "favorite" in data:
        db.set_favorite(word_id, bool(data["favorite"]))
    for field, limit in WORD_TEXT_FIELDS.items():
        if field in data:
            db.execute(f"UPDATE words SET {field} = ? WHERE id = ?",
                       (str(data[field]).strip()[:limit], word_id))
    # Return the updated word so the page can redraw that one card instead of
    # reloading the whole vocabulary and jumping to it.
    return {"ok": True, "word": db.get_word(word_id)}


def review_action(word_id, data):
    """An action on a review card — always on a press, never on its own:
    learned — take it out of reviews, postpone — put it off for a few days,
    resume — bring a postponed card back into today's queue."""
    if data.get("learned"):
        if not db.set_learned(word_id, True):
            raise ApiError(404, "Word not found")
        db.log_activity("learned", word_id)
        return {"ok": True, "learned": True}
    if data.get("postpone"):
        result = db.postpone_word(word_id)
        if result is None:
            raise ApiError(404, "Word not found")
        db.log_activity("postponed", word_id)
        return {"ok": True, **result}
    if data.get("resume"):
        if not db.resume_word(word_id):
            raise ApiError(404, "Word not found")
        db.log_activity("resumed", word_id)
        return {"ok": True, "resumed": True}
    raise ApiError(400, "Nothing to do with this card")


def undo(data):
    """Restore what was just deleted. The key lasts a day and works once."""
    try:
        kind = db.restore(str(data.get("token", "")))
    except db.RestoreConflict as clash:
        # Undo is never allowed to delete something newer to make room
        raise ApiError(409, str(clash)) from None
    if not kind:
        raise ApiError(410, "Too late to undo this one")
    return {"ok": True, "kind": kind}


def _warmup_today(fresh: bool = False) -> dict:
    """The sheet for today, built on the first look and kept for the rest of it."""
    day = date.today().isoformat()
    sheet = None if fresh else db.warmup_get(day)
    if sheet:
        # A sheet is kept all day, so one built before an update to drills.py
        # can be in an older shape. Repair it rather than throw the morning's
        # answers away; only an unreadable one is built again.
        fixed = drills.upgrade(sheet["items"])
        if fixed is None:
            sheet = None
        elif fixed != sheet["items"]:
            db.warmup_set_items(day, fixed)
            sheet["items"] = fixed
    if not sheet:
        items = drills.build(db.list_words(), day, db.warmup_recent_words(),
                             seed_extra="again" if fresh else "")
        db.warmup_save(day, items)
        sheet = db.warmup_get(day)
    return {"day": day, "items": sheet["items"], "answers": sheet["answers"],
            "titles": drills.TITLES, "notes": drills.NOTES,
            "history": db.warmup_history()}


def warmup(_=None):
    return _warmup_today()


def warmup_new(_=None):
    """Another sheet for the same day, for when this one is done."""
    return _warmup_today(fresh=True)


def book_answer(data):
    """Keep one answer to one exercise. The app checks it against the answer it
    was given with the exercise; this is the copy that outlasts the sheet."""
    try:
        unit = int(data["unit"])
    except (KeyError, TypeError, ValueError):
        raise ApiError(400, "A unit is needed") from None
    kind, item = str(data.get("kind", "")), str(data.get("item", ""))
    state, typed = str(data.get("state", "")), str(data.get("typed", ""))
    if not item:
        raise ApiError(400, "Which exercise?")
    try:
        book.save_answer(unit, kind, item, typed, state)
    except KeyError:
        raise ApiError(404, "No such unit") from None
    except ValueError as err:
        raise ApiError(400, f"Unknown drill or verdict: {err}") from None
    return {"ok": True}


def tip_known(data):
    known = data.get("known")
    if not isinstance(known, bool):
        raise ApiError(400, "Known or not?")
    if not tips.set_known(str(data.get("key", "")), known):
        raise ApiError(404, "Tip not found")
    return {"ok": True, "known": known}


def warmup_answer(data):
    """Record one answer. The app checks as you type; this is the honest copy,
    checked again here against the sheet the server holds."""
    day = date.today().isoformat()
    sheet = db.warmup_get(day)
    if not sheet:
        raise ApiError(404, "There is no sheet for today yet")
    item_id = str(data.get("id", ""))
    item = next((i for i in sheet["items"] if i["id"] == item_id), None)
    if not item:
        raise ApiError(404, "No such exercise on today's sheet")
    # Looking the answer up is its own state: not right, but not a wrong guess
    # either, and counting it as one would make the score a lie.
    shown = bool(data.get("shown"))
    typed = str(data.get("typed", ""))[:200]
    right = False if shown else drills.is_right(typed, item["answers"])
    answers = db.warmup_answer(day, item_id, typed, right, shown)
    if right:
        db.log_activity("warmup", item.get("word_id"))
    return {"ok": True, "right": right, "answers": item["answers"],
            "done": len(answers), "correct": sum(1 for a in answers.values() if a.get("right"))}


def complete_state(_=None):
    return filler.state()


def complete_run(data):
    """Start or stop the background job that fills out short cards."""
    if str(data.get("action")) == "stop":
        filler.stop()
        return filler.state()
    if not filler.start():
        return {**filler.state(), "started": False}
    return {**filler.state(), "started": True}


def import_file(data):
    """Read an export back in. It only adds — nothing is overwritten."""
    try:
        counts = db.import_all(data.get("file") if isinstance(data.get("file"), dict) else data)
    except ValueError as error:
        raise ApiError(400, str(error)) from None
    return {"ok": True, **counts}


def review_resume_all(_=None):
    """Bring every postponed card back into today's queue."""
    return {"ok": True, "resumed": db.resume_all()}


def stats(_=None):
    today = date.today().isoformat()
    return {
        "words": db.query("SELECT COUNT(*) AS n FROM words")[0]["n"],
        "materials": db.query("SELECT COUNT(*) AS n FROM materials")[0]["n"],
        "due": db.due_count(),
        "postponed": db.query("SELECT COUNT(*) AS n FROM words WHERE learned = 0 AND due > ?",
                              (today,))[0]["n"],
        "study": db.query("SELECT COUNT(*) AS n FROM words WHERE learned = 0")[0]["n"],
        "favorites": db.query("SELECT COUNT(*) AS n FROM words WHERE favorite = 1 AND learned = 0")[0]["n"],
        "learned": db.query("SELECT COUNT(*) AS n FROM words WHERE learned = 1")[0]["n"],
        "incomplete": db.incomplete_count(),
        "today": db.today_progress(),
        "categories": categories(),
        "collections": db.list_collections(),
        "levels": LEVELS,
    }


def progress(_=None):
    """Everything the statistics page draws, in one request."""
    return {"days": db.activity_days(56), "shape": db.shape_of_vocabulary(),
            "today": db.today_progress()}


QUIZ_POOL = 200      # cards drawn for one quiz: its ten questions and the wrong options
QUIZ_SIZE = 10


def quiz(params):
    kind = params.get("kind", "choice")
    pool = db.random_words(QUIZ_POOL, complete_only=kind == "gap")
    try:
        questions = build_quiz(pool, kind, QUIZ_SIZE)
    except ValueError:
        questions = []
    if len(questions) == QUIZ_SIZE:
        return {"questions": questions}
    # A small vocabulary, or an unlucky draw: look through all of it before
    # settling for a shorter quiz or saying there are too few words
    try:
        return {"questions": build_quiz(db.list_words(), kind, QUIZ_SIZE)}
    except ValueError as error:
        raise ApiError(400, str(error)) from None


LOGIN_PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>English Coach</title>
<style>body{font:16px/1.5 system-ui,sans-serif;margin:0;display:grid;place-items:center;
min-height:100vh;background:#f6f7f9;color:#16181d}form{background:#fff;padding:28px;
border-radius:14px;box-shadow:0 1px 3px #0002;display:grid;gap:12px;width:min(320px,86vw)}
h1{font-size:19px;margin:0}input,button{font:inherit;padding:10px 12px;border-radius:9px;
border:1px solid #d3d7de}button{background:#2d6cdf;color:#fff;border:0;cursor:pointer}
p{margin:0;color:#6b7280;font-size:14px}</style>
<form method="get" action="/">
  <h1>English Coach</h1>
  <p>Enter the password from your <code>.env</code> file.</p>
  <input type="password" name="token" autofocus autocomplete="current-password">
  <button type="submit">Sign in</button>
</form>
</html>
"""


def one_connection(method):
    """Answer a request over a single database connection."""
    @functools.wraps(method)
    def wrapped(self):
        with db.session():
            return method(self)
    return wrapped


class Handler(BaseHTTPRequestHandler):
    def _host_known(self) -> bool:
        """Refuse a request addressed to a name this app does not answer to.

        The app has no password by default, so anything that can reach it can
        change the vocabulary. A website cannot read our answers, but it can
        point a name of its own at this computer and have the browser send the
        request — this is the check that stops that.
        """
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip().lower().strip("[]")
        if not host or host == "localhost" or host in ALLOWED_HOSTS:
            return True
        if host == socket.gethostname().lower() or host.endswith(HOST_SUFFIXES):
            return True
        try:
            ipaddress.ip_address(host)      # a plain address cannot be re-pointed
            return True
        except ValueError:
            print(f"Refused a request addressed to “{host}”. If that is really you,"
                  f" add it in .env:  COACH_HOSTS={host}")
            return False

    def _same_page(self) -> bool:
        """Is this change coming from our own page, or from another site?

        Browsers tell us where a request started. A page on another address —
        even another port on this same computer — must not be able to add,
        delete or unlock anything here.
        """
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site and site != "same-origin" and site != "none":
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if not origin or origin == "null":
            return True      # curl, or a plain navigation: no other site involved
        return origin.split("//", 1)[-1].lower() == (self.headers.get("Host") or "").lower()

    def _allowed(self) -> bool:
        """Every request: the right name. Changes: our own page as well."""
        if not self._host_known():
            self._json(403, {"error": "This address is not one the app answers to"})
            return False
        if self.command in ("POST", "DELETE", "PUT", "PATCH") and not self._same_page():
            self._json(403, {"error": "This change did not come from the app's own page"})
            return False
        return True

    def _authorized(self) -> bool:
        if not TOKEN:
            return True
        morsel = SimpleCookie(self.headers.get("Cookie") or "").get(COOKIE_NAME)
        return bool(morsel and secrets.compare_digest(morsel.value.encode(), TOKEN.encode()))

    @one_connection
    def do_GET(self):
        if not self._allowed():
            return
        path, _, raw_query = self.path.partition("?")
        # parse_qs decodes %XX and plus signs itself, so a search with spaces works
        params = {key: values[0] for key, values in parse_qs(raw_query).items() if values}
        if TOKEN and (given := params.get("token")):
            if secrets.compare_digest(given.encode(), TOKEN.encode()):
                return self._redirect("/", f"{COOKIE_NAME}={TOKEN}; Path=/; Max-Age=31536000"
                                           "; HttpOnly; SameSite=Lax")
            return self._send(401, LOGIN_PAGE.encode(), "text/html; charset=utf-8")
        if path in STATIC and path in OPEN_PATHS:
            return self._static(path)
        if not self._authorized():
            if path.startswith("/api/"):
                return self._json(401, {"error": "Password required"})
            return self._send(401, LOGIN_PAGE.encode(), "text/html; charset=utf-8")
        if path in ("/", "/index.html"):
            return self._send(200, page_bytes(), "text/html; charset=utf-8", NO_CACHE)
        if path in STATIC:
            return self._static(path)
        if font := FONT_NAME.fullmatch(path):
            file = FONTS / font[1]
            if not file.is_file():
                return self._json(404, {"error": "Not found"})
            # A font file never changes under the same name
            return self._send(200, file.read_bytes(), "font/woff2",
                              {"Cache-Control": "public, max-age=31536000, immutable"})
        if path == "/api/assistant/state":
            return self._api(assistant_state)
        if path == "/api/deck":
            # One file with the cards inside it, for a phone with no server
            scope = params.get("collection") or ""
            size = params.get("size") or ""
            limit = int(size) if size.isdigit() and int(size) > 0 else None
            full = params.get("complete") == "1"
            name = "English Coach"
            if scope.isdigit():
                for collection in db.list_collections():
                    if collection["id"] == int(scope):
                        name = collection["name"]
                words = db.due_words(int(scope), limit, full)
            elif scope == "favorites":
                name, words = "Favourites", db.favorite_words()
            else:
                # Everything still in study: the point is to have plenty on the phone
                words = db.study_words(limit, full)
            stamp = date.today().isoformat()
            return self._send(200, deck.render(words, f"{name} — {len(words)} cards"),
                              "text/html; charset=utf-8",
                              {**NO_CACHE,
                               "Content-Disposition":
                                   f'attachment; filename="english-coach-{stamp}.html"'})

        if path == "/api/export":
            return self._export()
        self._api(lambda: self._get(path, params))

    @one_connection
    def do_POST(self):
        if not self._allowed():
            return
        if not self._authorized():
            return self._json(401, {"error": "Password required"})
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._json(413, {"error": f"Files are too large ({MAX_UPLOAD_MB} MB in total)"})
        raw = self.rfile.read(length)
        self._api(lambda: self._post(self.path, _body(raw)))

    @one_connection
    def do_DELETE(self):
        if not self._allowed():
            return
        if not self._authorized():
            return self._json(401, {"error": "Password required"})
        self._api(lambda: self._delete(self.path))

    def _static(self, path):
        file = WEB / path.lstrip("/")
        if not file.is_file():
            return self._json(404, {"error": "Not found"})
        return self._send(200, file.read_bytes(), STATIC[path], NO_CACHE)

    def _export(self):
        """The whole vocabulary in one file — so a copy lives off this computer."""
        body = json.dumps(db.export_all(), ensure_ascii=False, indent=1).encode("utf-8")
        name = f"english-coach-{date.today().isoformat()}.json"
        self._send(200, body, "application/json; charset=utf-8",
                   {"Content-Disposition": f'attachment; filename="{name}"'})

    def _get(self, path, params):
        if path == "/api/categories":
            return category_list()
        if path == "/api/collections":
            return collection_list()
        if path == "/api/stats":
            return stats()
        if path == "/api/materials":
            return {"materials": db.list_materials()}
        if path == "/api/words":
            return {"words": db.list_words()}
        if path == "/api/review":
            # collection — a collection id or a deck: favorites / learned / study
            scope = params.get("collection") or ""
            # One evening's deck. 0 or nothing means everything, as before.
            size = params.get("size") or ""
            limit = int(size) if size.isdigit() and int(size) > 0 else None
            full = params.get("complete") == "1"
            if scope == "favorites":
                return {"words": db.favorite_words()}
            if scope == "learned":
                return {"words": db.learned_words()}
            if scope == "study":
                return {"words": db.study_words(limit, full)}
            return {"words": db.due_words(int(scope) if scope.isdigit() else None, limit, full),
                    "due_total": db.due_count()}
        if path == "/api/quiz":
            return quiz(params)
        if path == "/api/complete":
            return complete_state()
        if path == "/api/warmup":
            return warmup()
        if path == "/api/irregulars":
            return irregular.listing()
        if path == "/api/tips":
            return tips.listing()
        if path == "/api/book":
            # params already holds plain strings, not lists
            if kind := params.get("kind", ""):
                if kind not in book.KINDS:
                    raise ApiError(400, "No such exercise")
                return book.sheet(kind)
            return book.overview()
        if path == "/api/progress":
            return progress()
        raise ApiError(404, "Not found")

    def _post(self, path, data):
        simple = {
            "/api/start": chat_start,
            "/api/chat": chat_send,
            "/api/materials": material_create,
            "/api/words": word_create,
            "/api/words/from-material": material_add_words,
            "/api/categories": category_create,
            "/api/collections": collection_create,
            "/api/review/resume-all": review_resume_all,
            "/api/complete": complete_run,
            "/api/warmup": warmup_new,
            "/api/warmup/answer": warmup_answer,
            "/api/book/answer": book_answer,
            "/api/tips/known": tip_known,
            "/api/import": import_file,
            "/api/undo": undo,
            "/api/assistant": assistant_send,
            "/api/assistant/confirm": assistant_confirm,
            "/api/assistant/reset": assistant_reset,
            "/api/assistant/plan/clear": assistant_plan_clear,
        }
        if path in simple:
            return simple[path](data)
        if match := re.fullmatch(r"/api/words/(\d+)/examples", path):
            return example_add(int(match[1]), data)
        if match := re.fullmatch(r"/api/words/(\d+)/enrich", path):
            return word_enrich(int(match[1]))
        if match := re.fullmatch(r"/api/words/(\d+)/collections", path):
            return word_collection(int(match[1]), data)
        if match := re.fullmatch(r"/api/collections/(\d+)", path):
            return collection_rename(int(match[1]), data)
        if match := re.fullmatch(r"/api/categories/(\d+)", path):
            return category_rename(int(match[1]), data)
        if match := re.fullmatch(r"/api/materials/(\d+)", path):
            return material_update(int(match[1]), data)
        if match := re.fullmatch(r"/api/words/(\d+)", path):
            return word_update(int(match[1]), data)
        if match := re.fullmatch(r"/api/review/(\d+)", path):
            return review_action(int(match[1]), data)
        raise ApiError(404, "Not found")

    def _delete(self, path):
        if match := re.fullmatch(r"/api/words/(\d+)/examples/(\d+)", path):
            return example_delete(int(match[1]), int(match[2]))
        if match := re.fullmatch(r"/api/collections/(\d+)", path):
            return collection_delete(int(match[1]))
        if match := re.fullmatch(r"/api/categories/(\d+)", path):
            return category_delete(int(match[1]))
        if match := re.fullmatch(r"/api/words/(\d+)", path):
            token = db.delete_word(int(match[1]))
            if not token:
                raise ApiError(404, "Word not found")
            return {"ok": True, "undo": token}
        if match := re.fullmatch(r"/api/materials/(\d+)", path):
            token = db.delete_material(int(match[1]))
            if not token:
                raise ApiError(404, "Lesson not found")
            return {"ok": True, "undo": token}
        raise ApiError(404, "Not found")

    def _api(self, action):
        try:
            self._json(200, action())
        except ApiError as error:
            self._json(error.status, {"error": str(error)})
        except LlmError as error:
            # Already in plain words and free of paths: the model was busy, out
            # of its limit, or the key is wrong. Say that, not "something went wrong".
            # 502, not 503: the page reads 503 as "the app itself is offline".
            self._json(502, {"error": str(error)})
        except ValueError as error:
            self._json(400, {"error": str(error)})
        except Exception:
            # An unexpected exception may carry a file path or SQL in its text,
            # so it never reaches the browser — only the terminal, where you see it.
            print(f"\n--- Error on {self.command} {self.path} ---")
            traceback.print_exc()
            self._json(500, {"error": "Something went wrong. Look at the terminal for details."})

    def _json(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _redirect(self, location: str, cookie: str | None = None):
        self.send_response(303)
        self.send_header("Location", location)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None):
        # A vocabulary of ~900 cards is about 700 KB of JSON. Compression cuts
        # that by almost an order of magnitude, and the browser unpacks it itself.
        encoding = None
        if len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            body, encoding = gzip.compress(body, 6), "gzip"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if encoding:
            self.send_header("Content-Encoding", encoding)
        self.send_header("Vary", "Accept-Encoding")
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # keep the terminal free of request logs
        pass


def keep_backing_up():
    """One copy a day, for as long as the app runs.

    It used to be made only at start-up, so a server left running for a month
    kept the copy from the day it was started and nothing else.
    """
    while True:
        time.sleep(1800)
        try:
            db.backup()
        except Exception as error:      # a failed copy must never stop the app
            print(f"Could not make today's backup: {error}")


def main():
    db.init()
    print(f"Database: {db.DB}")
    if not db.query("SELECT 1 FROM seed_applied LIMIT 1"):
        print("The learning material is not loaded into it yet. To load it: python seed.py")
    swept = db.sweep_orphans()
    if swept:
        print(f"Tidied up {swept} collection entries that pointed at nothing.")
    copy = db.backup()
    if copy:
        print(f"Backup of today: {copy}")
    threading.Thread(target=keep_backing_up, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://127.0.0.1:{PORT}"
    print(f"English Coach is running at {url}  (stop: Ctrl+C)")
    if HOST == "0.0.0.0":
        name = socket.gethostname().lower()
        print(f"From your other devices (Tailscale): http://{name}:{PORT}")
    if TOKEN:
        print(f"Password is on: first visit {url}/?token=… (the value of COACH_TOKEN)")
    if OPEN_BROWSER:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBye! See you next session.")


if __name__ == "__main__":
    main()
