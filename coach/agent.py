"""The conversation coach: keeps the dialogue history and calls the model."""

from .llm import chat_reply
from .prompts import OPENING_REQUEST, SYSTEM_PROMPT

MAX_HISTORY = 16   # how many recent messages go to the model (more means a costlier request)
KEEP_HISTORY = 60  # how many stay in memory, so a session does not grow forever


class EnglishCoach:
    def __init__(self):
        self.history: list[dict] = []

    def start(self) -> str:
        """Start of a session: the coach says hello and asks the first question."""
        return self.reply(OPENING_REQUEST)

    def reply(self, user_text: str) -> str:
        """Send the learner's message and return the coach's reply."""
        self.history.append({"role": "user", "text": user_text})
        try:
            answer = chat_reply(SYSTEM_PROMPT, self._window())
        except Exception:
            self.history.pop()  # never leave a message without an answer
            raise
        self.history.append({"role": "assistant", "text": answer})
        if len(self.history) > KEEP_HISTORY:
            del self.history[:-KEEP_HISTORY]
        return answer

    def _window(self) -> list[dict]:
        """Recent messages; the window has to start with a user message."""
        window = self.history[-MAX_HISTORY:]
        while window and window[0]["role"] != "user":
            window = window[1:]
        return window
