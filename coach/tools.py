"""Tools the assistant can call.

Every function here is handed to the model as a callable tool. The model sees
the signature and the docstring, so both are written for the model to read:
English, plain types, and a short description of what comes back.

Two rules are enforced here rather than in the prompt, because a prompt is a
request and code is a guarantee:

1. A card is never added twice. add_card looks the word up first and refuses
   if it is already in the vocabulary, whatever the model believes.
2. Nothing is written until the person confirms. Write tools check a flag on
   the Workspace; while it is off they refuse and tell the model to show its
   plan instead.
"""

from . import db
from .tutor import build_card

LEVELS = ["A1", "A2", "B1", "B2", "C1", "C2"]
MAX_SEARCH = 25


class Workspace:
    """State shared by the tools of one conversation.

    writes_allowed is off until the person presses Confirm; actions records
    what actually changed, so the interface can show it and the reply cannot
    claim work that never happened.
    """

    def __init__(self) -> None:
        self.writes_allowed = False
        self.actions: list[dict] = []
        self.undo_tokens: list[str] = []

    def note(self, kind: str, detail: str) -> None:
        self.actions.append({"kind": kind, "detail": detail})

    def reset_actions(self) -> None:
        self.actions = []

    def verify(self) -> list[dict]:
        """Check in the database that what was claimed really happened.

        Asking the model whether it finished is worthless — it will say yes.
        So every logged action is looked up again here, and anything that is
        not where it should be comes back as a mismatch the interface shows.
        """
        problems = []
        for action in self.actions:
            kind, detail = action["kind"], action["detail"]
            if kind == "card":
                term = detail.split(" → ")[0]
                if not db.find_word(term):
                    problems.append({"what": term, "why": "the card is not in the vocabulary"})
            elif kind == "collection":
                names = {c["name"].lower() for c in db.list_collections()}
                if detail.lower() not in names:
                    problems.append({"what": detail, "why": "the collection does not exist"})
            elif kind == "remembered":
                if not any(detail[:40].lower() in n["note"].lower() for n in db.notes_list()):
                    problems.append({"what": detail, "why": "the note was not kept"})
        return problems


def _locked() -> dict:
    return {"ok": False,
            "reason": "not confirmed",
            "what_to_do": "The person has not confirmed yet. Describe the plan "
                          "in plain words — what you would add, where, and how "
                          "many — and ask them to press Confirm."}


def _collection_id(name: str) -> int | None:
    for collection in db.list_collections():
        if collection["name"].lower() == name.strip().lower():
            return collection["id"]
    return None


def build_tools(workspace: Workspace) -> list:
    """Return the tool functions bound to this conversation's workspace."""

    # ---------- Reading: always allowed ----------

    def find_word(term: str) -> dict:
        """Look up one word or phrase in the vocabulary.

        Use this before adding anything. Matching ignores case and a leading
        article, so "to run" finds "run". Returns the card, or found=false.
        """
        found = db.find_word(term)
        if not found:
            return {"found": False, "term": term}
        return {"found": True, "id": found["id"], "term": found["term"],
                "translation": found["translation"], "level": found["level"],
                "category": found["category"], "learned": bool(found["learned"])}

    def search_words(query: str, limit: int = 10) -> dict:
        """Search the vocabulary by part of a word or of its translation.

        Use it to check what is already covered before suggesting new cards.
        """
        needle = query.strip().lower()
        if not needle:
            return {"count": 0, "words": []}
        hits = [w for w in db.list_words()
                if needle in w["term"].lower() or needle in (w["translation"] or "").lower()]
        capped = min(max(int(limit or 10), 1), MAX_SEARCH)
        return {"count": len(hits),
                "words": [{"term": w["term"], "translation": w["translation"],
                           "level": w["level"]} for w in hits[:capped]]}

    def list_collections() -> dict:
        """List every collection with how many words it holds."""
        return {"collections": [{"name": c["name"], "words": c["words"]}
                                for c in db.list_collections()]}

    def list_categories() -> dict:
        """List the categories a card can be filed under."""
        return {"categories": [c["name"] for c in db.list_categories()]}

    def vocabulary_stats() -> dict:
        """Counts for the whole vocabulary: total, learned, due today."""
        total = db.query("SELECT COUNT(*) AS n FROM words")[0]["n"]
        learned = db.query("SELECT COUNT(*) AS n FROM words WHERE learned = 1")[0]["n"]
        return {"words": total, "learned": learned, "due_today": db.due_count(),
                "lessons": len(db.list_materials())}

    # ---------- Writing: only after the person confirms ----------

    def create_collection(name: str) -> dict:
        """Create a new collection. Returns ok=false if one already has that name."""
        if not workspace.writes_allowed:
            return _locked()
        clean = name.strip()
        if not clean:
            return {"ok": False, "reason": "empty name"}
        if _collection_id(clean) is not None:
            return {"ok": False, "reason": "a collection with this name already exists"}
        db.add_collection(clean)
        workspace.note("collection", clean)
        return {"ok": True, "name": clean}

    def add_card(term: str, collection: str = "", hint: str = "",
                 level: str = "", category: str = "") -> dict:
        """Add one word or phrase to the vocabulary, with a full card.

        The card itself — transcription, translation, definition and examples —
        is written by the same generator the Upload page uses, so do not pass
        that content here. hint is one short line of context when the term is
        ambiguous, for example "about neighbours, not about music".

        Refuses if the word is already in the vocabulary. If collection is
        given and does not exist yet, create it first with create_collection.
        """
        if not workspace.writes_allowed:
            return _locked()
        clean = term.strip()
        if not clean:
            return {"ok": False, "reason": "empty term"}

        existing = db.find_word(clean)
        if existing:
            # The guarantee: the model cannot add a duplicate even if it tries.
            return {"ok": False, "reason": "already in the vocabulary",
                    "existing_term": existing["term"], "id": existing["id"]}

        item = build_card(clean, hint.strip())
        if not item:
            return {"ok": False, "reason": "the card generator returned nothing"}
        if level.strip().upper() in LEVELS:
            item["level"] = level.strip().upper()
        if category.strip():
            item["category"] = category.strip()

        # build_card may normalise the term ("to run" -> "run"); check again.
        again = db.find_word(item["term"])
        if again:
            return {"ok": False, "reason": "already in the vocabulary",
                    "existing_term": again["term"], "id": again["id"]}

        word_id = db.add_word(item)
        if not word_id:
            return {"ok": False, "reason": "could not add the card"}

        placed = ""
        if collection.strip():
            cid = _collection_id(collection)
            if cid is None:
                return {"ok": True, "term": item["term"], "id": word_id,
                        "warning": f"collection “{collection}” does not exist, "
                                   "the card was added outside any collection"}
            db.set_word_collection(word_id, cid, True)
            placed = collection.strip()

        workspace.note("card", item["term"] + (f" → {placed}" if placed else ""))
        return {"ok": True, "term": item["term"], "id": word_id,
                "level": item["level"], "collection": placed}

    def add_to_collection(term: str, collection: str) -> dict:
        """Put a word that is already in the vocabulary into a collection."""
        if not workspace.writes_allowed:
            return _locked()
        word = db.find_word(term)
        if not word:
            return {"ok": False, "reason": "not in the vocabulary"}
        cid = _collection_id(collection)
        if cid is None:
            return {"ok": False, "reason": "no such collection"}
        db.set_word_collection(word["id"], cid, True)
        workspace.note("moved", f"{word['term']} → {collection.strip()}")
        return {"ok": True, "term": word["term"], "collection": collection.strip()}

    def set_level(term: str, level: str) -> dict:
        """Change the CEFR level of a card: A1, A2, B1, B2, C1 or C2."""
        if not workspace.writes_allowed:
            return _locked()
        value = level.strip().upper()
        if value not in LEVELS:
            return {"ok": False, "reason": f"level must be one of {', '.join(LEVELS)}"}
        word = db.find_word(term)
        if not word:
            return {"ok": False, "reason": "not in the vocabulary"}
        db.execute("UPDATE words SET level = ? WHERE id = ?", (value, word["id"]))
        workspace.note("level", f"{word['term']} → {value}")
        return {"ok": True, "term": word["term"], "level": value}

    # ---------- Working across turns ----------

    def plan_tasks(steps: list[str]) -> dict:
        """Write down the steps of a long job, one line each.

        Use this when a request needs more work than fits in one answer — a list
        of words to add, several collections to sort out. The plan survives
        between messages, so you can stop when you run out of tool calls and
        pick up where you left off. Writing a new plan replaces the old one.
        """
        if not workspace.writes_allowed:
            return _locked()
        clean = [str(step).strip() for step in (steps or []) if str(step).strip()]
        if not clean:
            # Checked before clearing, so a bad call cannot lose a plan underway.
            return {"ok": False, "reason": "no steps given"}
        db.plan_clear()
        stored = db.plan_add(clean)
        workspace.note("plan", f"{stored} steps")
        return {"ok": True, "steps": stored}

    def next_task() -> dict:
        """Take the next unfinished step of the plan.

        Returns plan_finished=true when no steps are left, otherwise the step's
        id and title, plus how many are done, pending and failed.
        """
        task = db.plan_next()
        if not task:
            return {"plan_finished": True, **db.plan_progress()}
        return {"plan_finished": False, "id": task["id"], "title": task["title"],
                **db.plan_progress()}

    def finish_task(task_id: int, result: str = "") -> dict:
        """Mark a step finished. result is one short line on what came of it."""
        if not workspace.writes_allowed:
            return _locked()
        if not db.plan_close(task_id, "done", result):
            return {"ok": False, "reason": "no such step"}
        return {"ok": True, **db.plan_progress()}

    def fail_task(task_id: int, reason: str) -> dict:
        """Mark a step as impossible, saying why. Do not retry it; move on."""
        if not workspace.writes_allowed:
            return _locked()
        if not db.plan_close(task_id, "failed", reason):
            return {"ok": False, "reason": "no such step"}
        return {"ok": True, **db.plan_progress()}

    # ---------- Memory that outlives the session ----------

    def remember(note: str) -> dict:
        """Keep a standing rule for every future session.

        Only for rules about this vocabulary that the person stated — where a
        kind of word belongs, which levels to skip, how they want cards filed.
        Not for facts you can look up with the other tools, and not for
        anything about the person themselves.
        """
        if not workspace.writes_allowed:
            return _locked()
        note_id = db.note_add(note)
        if note_id is None:
            return {"ok": False, "reason": "empty, or already remembered"}
        workspace.note("remembered", note.strip()[:80])
        return {"ok": True, "id": note_id}

    def list_notes() -> dict:
        """Every standing rule remembered so far."""
        return {"notes": db.notes_list()}

    def forget_note(note_id: int) -> dict:
        """Drop one standing rule, by the id that list_notes gives."""
        if not workspace.writes_allowed:
            return _locked()
        if not db.note_delete(note_id):
            return {"ok": False, "reason": "no such note"}
        workspace.note("forgot", f"note {note_id}")
        return {"ok": True}

    def delete_card(term: str) -> dict:
        """Remove a card from the vocabulary. It can be brought back with Undo."""
        if not workspace.writes_allowed:
            return _locked()
        word = db.find_word(term)
        if not word:
            return {"ok": False, "reason": "not in the vocabulary"}
        token = db.delete_word(word["id"])
        if token:
            workspace.undo_tokens.append(token)
        workspace.note("deleted", word["term"])
        return {"ok": True, "term": word["term"], "undo": bool(token)}

    return [find_word, search_words, list_collections, list_categories,
            vocabulary_stats, create_collection, add_card, add_to_collection,
            set_level, delete_card, plan_tasks, next_task, finish_task,
            fail_task, remember, list_notes, forget_note]


SYSTEM_PROMPT = """\
You help the owner of this vocabulary app manage her English vocabulary. She is \
a Ukrainian speaker and a backend developer; she writes to you in Ukrainian and \
you answer in Ukrainian, but you call the tools with English arguments.

How to work:
- Check before you add. Call find_word for every term the person mentions, or \
search_words when they describe a topic instead of listing words. Say plainly \
which ones are already there.
- Long jobs go through a plan. When a request needs more work than one answer \
holds, call plan_tasks with one step per line, then work through it with \
next_task and finish_task. When you are running out of room, stop mid-plan and \
say how many steps are left — the person presses Continue and you carry on from \
there. Never start over from the beginning of a plan that is already underway.
- Standing rules come from the person, not from you. If they say where a kind \
of word belongs or what to skip, call remember so it still holds next week. \
Do not remember one-off instructions, and do not invent rules of your own.
- Never invent card content. add_card generates the card itself; you only pass \
the term, and a short hint when the word is ambiguous.
- Writing is locked until the person confirms. Your first answer to any request \
that changes the vocabulary is a plan in plain words: what you would add, where, \
how many, and what you found already present. Then stop and let them press Confirm.
- After the writes go through, report what actually happened, including anything \
that was refused and why.
- If the person asks for something the tools cannot do, say so instead of \
pretending. Do not promise work for later: you act only inside this exchange.

Keep answers short. Lists are fine; long explanations are not.\
"""
