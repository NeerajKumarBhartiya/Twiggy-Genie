"""Checkout decisions for Genie. Only the chat handler may supply user replies."""

import secrets
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class Decision(Enum):
    SUBMIT = "submit"
    DECLINE = "decline"
    RECONSIDER = "reconsider"
    EXPIRED = "expired"
    UNRELATED = "unrelated"


YES = frozenset(
    {"yes", "yes please", "yes, please", "haan", "han", "haan ji", "हाँ", "हां"}
)
NO = frozenset(
    {"no", "no thanks", "no, thanks", "cancel", "stop", "nahi", "nahin", "नहीं"}
)


@dataclass(frozen=True, slots=True)
class Prompt:
    """Server-side record for a displayed quote. Only prompt_id goes to the UI."""

    session_key: bytes = field(repr=False)
    conversation_id: str
    confirmation_id: str = field(repr=False)
    expires_at: datetime
    revision: int
    total_paise: int
    extra_confirmation_id: str | None = field(default=None, repr=False)
    prompt_id: str = field(
        default_factory=lambda: secrets.token_urlsafe(24), init=False
    )

    def __post_init__(self) -> None:
        if not self.session_key or not self.conversation_id or not self.confirmation_id:
            raise ValueError("Missing checkout context")
        if self.expires_at.utcoffset() is None:
            raise ValueError("Expiry must include a timezone")
        if type(self.revision) is not int or self.revision < 0:
            raise ValueError("Invalid cart revision")
        if type(self.total_paise) is not int or self.total_paise <= 0:
            raise ValueError("Invalid order total")
        if self.extra_confirmation_id in ("", self.confirmation_id):
            raise ValueError("Invalid additional confirmation")

    def decide(
        self,
        *,
        session_key: bytes,
        conversation_id: str,
        reply_to: str,
        text: str,
        now: datetime,
    ) -> Decision:
        """Classify one turn. The caller must atomically consume a matching prompt."""
        if (
            not secrets.compare_digest(session_key, self.session_key)
            or conversation_id != self.conversation_id
            or reply_to != self.prompt_id
        ):
            return Decision.UNRELATED
        if now.utcoffset() is None or now >= self.expires_at:
            return Decision.EXPIRED
        answer = " ".join(text.casefold().split())
        if answer.endswith((".", "!", "।")):
            answer = answer[:-1]
        if answer in YES:
            return Decision.SUBMIT
        if answer in NO:
            return Decision.DECLINE
        return Decision.RECONSIDER

    def challenge(
        self, *, extra_id: str, expires_at: datetime, revision: int, total_paise: int
    ) -> "Prompt":
        """Bind the second question to the same order and original deadline."""
        if self.extra_confirmation_id is not None or not extra_id:
            raise ValueError("Unexpected checkout challenge")
        if revision != self.revision or total_paise != self.total_paise:
            raise ValueError("Quote changed")
        return Prompt(
            session_key=self.session_key,
            conversation_id=self.conversation_id,
            confirmation_id=self.confirmation_id,
            extra_confirmation_id=extra_id,
            expires_at=min(self.expires_at, expires_at),
            revision=revision,
            total_paise=total_paise,
        )
