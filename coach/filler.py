"""Filling out short cards in the background.

A card added from a list is only a word and a translation. Completing one is a
model request, and doing five hundred of them by hand is not work anyone will
do — so this goes through them on its own, slowly enough for the free tier, and
reports where it has got to. It is stopped by pressing Stop, by running out of
cards, or by the daily limit answering back three times.

Nothing here is lost if the server is restarted: the work to do is simply "the
cards that still have no examples", so it picks up from wherever it was.
"""

import threading
import time

from . import db
from .llm import LlmError
from .tutor import build_card

PAUSE = 12            # seconds between requests: the free tier allows about ten a minute
QUOTA_WAIT = 600      # the daily limit answered: wait this long before trying again
QUOTA_GIVE_UP = 3     # how many of those waits before stopping for the day


class Filler:
    """One background job. Only one runs at a time."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.running = False
        self.done = 0
        self.failed = 0
        self.current = ""
        self.message = ""
        self._skip: set[int] = set()

    def state(self) -> dict:
        return {"running": self.running, "done": self.done, "failed": self.failed,
                "left": db.incomplete_count(), "current": self.current,
                "message": self.message}

    def start(self) -> bool:
        with self._lock:
            if self.running:
                return False
            if not db.incomplete_count():
                self.message = "Every card already has examples."
                return False
            self.running = True
            self.done = self.failed = 0
            self.current = ""
            self.message = ""
            self._skip = set()
            self._thread = threading.Thread(target=self._work, daemon=True)
            self._thread.start()
            return True

    def stop(self) -> None:
        self.running = False
        self.message = "Stopped."

    def _wait(self, seconds: float) -> bool:
        """Sleep in short steps so Stop is felt at once. False means: stop now."""
        until = time.monotonic() + seconds
        while True:
            left = until - time.monotonic()
            if left <= 0:
                return self.running
            if not self.running:
                return False
            time.sleep(min(0.5, left))   # never longer than what is left to wait

    def _work(self) -> None:
        quota_hits = 0
        try:
            while self.running:
                row = db.next_incomplete(self._skip)
                if not row:
                    self.message = ("Every card has examples now." if not self._skip
                                    else f"Done. {len(self._skip)} could not be built.")
                    break
                self.current = row["term"]
                try:
                    item = build_card(row["term"])
                except LlmError as error:
                    text = str(error).lower()
                    if "limit" in text or "quota" in text:
                        quota_hits += 1
                        if quota_hits >= QUOTA_GIVE_UP:
                            self.message = ("The free daily limit is used up."
                                            " Start it again tomorrow — it carries on"
                                            " from where it stopped.")
                            break
                        self.message = f"Waiting out the free limit ({quota_hits})…"
                        if not self._wait(QUOTA_WAIT):
                            break
                        continue
                    # Something about this one card: leave it and move on
                    self._skip.add(row["id"])
                    self.failed += 1
                    self.message = f"{row['term']}: {error}"
                    if not self._wait(PAUSE):
                        break
                    continue
                if item:
                    db.complete_word(row["id"], item)
                    after = db.get_word(row["id"]) or {}
                    if after.get("examples"):
                        self.done += 1
                        self.message = ""
                    else:
                        # It was written and the card is still short. Without
                        # this the same card would come back for ever, a
                        # request every twelve seconds, until the quota is gone.
                        self._skip.add(row["id"])
                        self.failed += 1
                        self.message = f"{row['term']}: nothing could be built for it"
                else:
                    self._skip.add(row["id"])
                    self.failed += 1
                if not self._wait(PAUSE):
                    break
        except Exception as error:                      # never take the server down
            self.message = f"Stopped after an unexpected error: {error}"
        finally:
            self.running = False
            self.current = ""


filler = Filler()
