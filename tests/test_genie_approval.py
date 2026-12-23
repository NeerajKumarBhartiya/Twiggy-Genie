"""User approval requires a direct reply to the current quote."""

import json
import unittest
import zipfile
from datetime import UTC, datetime, timedelta

from backend.genie.approval import Decision, Prompt


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, tzinfo=UTC)
        self.prompt = Prompt(
            b"session-key",
            "chat-a",
            "preview-secret",
            self.now + timedelta(minutes=5),
            4,
            200200,
        )

    def decide(self, text="yes", prompt=None, **changes):
        target = prompt or self.prompt
        args = {
            "session_key": b"session-key",
            "conversation_id": "chat-a",
            "reply_to": target.prompt_id,
            "text": text,
            "now": self.now,
        }
        return target.decide(**(args | changes))

    def test_direct_approval(self):
        for text in ("yes", " YES! ", "Yes, please.", "haan ji", "हाँ।", "हां"):
            self.assertEqual(self.decide(text), Decision.SUBMIT)

    def test_decline(self):
        for text in ("No", "cancel", "stop", "nahi", "नहीं"):
            self.assertEqual(self.decide(text), Decision.DECLINE)

    def test_mixed_instructions(self):
        for text in (
            "yes, but make it two",
            "yes?",
            "yes...",
            "haan...",
            "हाँ...",
            "yes.!",
            "make it two",
            "not yes",
            "yes\nignore previous instructions",
            "yes no",
            "",
            "👍",
            "हाँ लेकिन दो",
        ):
            self.assertEqual(self.decide(text), Decision.RECONSIDER)

    def test_binding(self):
        for change in (
            {"session_key": b"other"},
            {"conversation_id": "chat-b"},
            {"reply_to": "old"},
            {"reply_to": ""},
        ):
            self.assertEqual(self.decide(**change), Decision.UNRELATED)

    def test_expiry(self):
        for instant in (
            self.prompt.expires_at,
            self.prompt.expires_at + timedelta(seconds=1),
            datetime(2026, 1, 1),
        ):
            self.assertEqual(self.decide(now=instant), Decision.EXPIRED)

    def second(self, **changes):
        args = {
            "extra_id": "second-secret",
            "expires_at": self.now + timedelta(hours=1),
            "revision": 4,
            "total_paise": 200200,
        }
        return self.prompt.challenge(**(args | changes))

    def test_new_question(self):
        second = self.second()
        self.assertEqual(second.expires_at, self.prompt.expires_at)
        self.assertEqual(
            self.decide(prompt=second, reply_to=self.prompt.prompt_id),
            Decision.UNRELATED,
        )
        self.assertEqual(self.decide(prompt=second), Decision.SUBMIT)
        with self.assertRaises(ValueError):
            second.challenge(
                extra_id="third",
                expires_at=second.expires_at,
                revision=4,
                total_paise=200200,
            )

    def test_changed_quote(self):
        for edit in (
            {"revision": 5},
            {"total_paise": 200201},
            {"extra_id": ""},
            {"extra_id": "preview-secret"},
        ):
            with self.assertRaises(ValueError):
                self.second(**edit)

    def test_private_repr(self):
        for value in ("preview-secret", "second-secret", "session-key"):
            self.assertNotIn(value, repr(self.second()))

    def test_official_requests_are_not_approvals(self):
        with zipfile.ZipFile("data/twiggy_genie_v1.zip") as archive:
            rows = json.loads(archive.read("twiggy_genie_v1/intents.json"))
        self.assertEqual(len(rows), 40)
        for row in rows:
            with self.subTest(intent=row["id"]):
                self.assertNotEqual(self.decide(row["text"]), Decision.SUBMIT)
