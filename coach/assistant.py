"""The assistant: a chat that can change the vocabulary through tools.

One instance holds one conversation. Writing stays locked until confirm() is
called, so the usual exchange is: the person describes a task, the assistant
checks the database and answers with a plan, the person presses Confirm, and
only then do the write tools start working.
"""

from . import db
from .llm import agent_reply
from .tools import SYSTEM_PROMPT, Workspace, build_tools

MAX_HISTORY = 20   # how many recent messages go to the model
KEEP_HISTORY = 60  # how many stay in memory, so a long session does not grow forever
MAX_CALLS = 20     # tool calls allowed in one turn


class Assistant:
    def __init__(self) -> None:
        self.history: list[dict] = []
        self.workspace = Workspace()

    def confirm(self) -> None:
        """Unlock the write tools for the rest of this conversation."""
        self.workspace.writes_allowed = True

    def reset(self) -> None:
        """Start a new conversation; writing is locked again.

        The plan and the standing rules stay: they live in the database on
        purpose, so an unfinished job is not lost by clearing the screen.
        """
        self.history = []
        self.workspace = Workspace()

    def _prompt(self) -> str:
        """The system prompt with the standing rules and the open plan attached.

        Both live in the database rather than in this object, so they survive a
        new session and a restart — that is what makes Continue work at all.
        """
        parts = [SYSTEM_PROMPT]
        notes = db.notes_list()
        if notes:
            parts.append("Standing rules the person asked you to keep:\n"
                         + "\n".join(f"- [{n['id']}] {n['note']}" for n in notes))
        progress = db.plan_progress()
        if progress["pending"]:
            left = [t for t in db.plan_list() if t["status"] == "pending"]
            parts.append(f"A plan is already under way: {progress['done']} of "
                         f"{progress['total']} steps done, {progress['pending']} left. "
                         "Carry on from the next unfinished step — do not start again.\n"
                         + "\n".join(f"- [{t['id']}] {t['title']}" for t in left[:25]))
        return "\n\n".join(parts)

    def reply(self, user_text: str) -> dict:
        """Send one message and return the answer plus what actually changed."""
        self.workspace.reset_actions()
        self.history.append({"role": "user", "text": user_text})
        try:
            answer = agent_reply(self._prompt(), self._window(),
                                 build_tools(self.workspace), MAX_CALLS)
        except Exception:
            self.history.pop()  # do not leave a message without an answer
            raise
        self.history.append({"role": "assistant", "text": answer})
        if len(self.history) > KEEP_HISTORY:
            del self.history[:-KEEP_HISTORY]
        return {"text": answer,
                "actions": list(self.workspace.actions),
                "problems": self.workspace.verify(),
                "plan": db.plan_progress(),
                "notes": db.notes_list(),
                "writes_allowed": self.workspace.writes_allowed}

    def _window(self) -> list[dict]:
        """Recent messages; the window has to start with a user message."""
        window = self.history[-MAX_HISTORY:]
        while window and window[0]["role"] != "user":
            window = window[1:]
        return window
