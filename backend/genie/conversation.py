"""Coordinate checkout turns for one authenticated conversation."""

from dataclasses import dataclass, field
from datetime import datetime
from threading import Lock

from backend.genie.approval import Decision, Prompt


@dataclass(frozen=True, slots=True)
class Turn:
    """Internal result. Only a successful claim carries placement credentials."""

    decision: Decision
    generation: int
    claimed: Prompt | None = field(default=None, repr=False)


class Conversation:
    """Single-process guard. The commerce service still verifies each placement."""

    def __init__(self, session_key: bytes, conversation_id: str):
        if not session_key or not conversation_id:
            raise ValueError("Missing conversation identity")
        self._key = session_key
        self._chat = conversation_id
        self._lock = Lock()
        self._generation = 0
        self._pending: Prompt | None = None
        self._claimed: Turn | None = None

    def invalidate(self) -> int:
        """Call before starting a new search, cart edit or preview request."""
        with self._lock:
            self._generation += 1
            self._pending = None
            self._claimed = None
            return self._generation

    def preview(
        self,
        generation: int,
        *,
        confirmation_id: str,
        expires_at: datetime,
        revision: int,
        total_paise: int,
    ) -> str:
        """Accept one preview for the current generation and return a public reply ID."""
        with self._lock:
            if (
                generation != self._generation
                or self._pending is not None
                or self._claimed is not None
            ):
                raise ValueError("Superseded preview")
            self._pending = Prompt(
                self._key,
                self._chat,
                confirmation_id,
                expires_at,
                revision,
                total_paise,
            )
            self._generation += 1
            return self._pending.prompt_id

    def reply(
        self,
        *,
        session_key: bytes,
        conversation_id: str,
        reply_to: str,
        text: str,
        now: datetime,
        current_revision: int,
    ) -> Turn:
        """Consume a matching reply once. Never hold the lock during a tool call."""
        with self._lock:
            prompt = self._pending
            if prompt is None:
                return Turn(Decision.UNRELATED, self._generation)
            decision = prompt.decide(
                session_key=session_key,
                conversation_id=conversation_id,
                reply_to=reply_to,
                text=text,
                now=now,
            )
            if decision is Decision.UNRELATED:
                return Turn(decision, self._generation)
            self._pending = None
            self._generation += 1
            if decision is Decision.SUBMIT:
                if (
                    type(current_revision) is not int
                    or current_revision != prompt.revision
                ):
                    return Turn(Decision.RECONSIDER, self._generation)
                self._claimed = Turn(decision, self._generation, prompt)
                return self._claimed
            return Turn(decision, self._generation)

    def challenge(
        self,
        turn: Turn,
        *,
        extra_id: str,
        expires_at: datetime,
        revision: int,
        total_paise: int,
    ) -> str:
        """Show a second question only for the outstanding placement attempt."""
        with self._lock:
            if self._claimed is not turn or turn.claimed is None:
                raise ValueError("Superseded placement")
            self._claimed = None
            self._generation += 1
            self._pending = turn.claimed.challenge(
                extra_id=extra_id,
                expires_at=expires_at,
                revision=revision,
                total_paise=total_paise,
            )
            return self._pending.prompt_id

    def finish(self, turn: Turn) -> None:
        """Forget a completed or failed attempt without disturbing a newer turn."""
        with self._lock:
            if self._claimed is turn:
                self._claimed = None
                self._generation += 1
