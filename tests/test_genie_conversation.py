"""Conversation-level confirmation tests with synthetic sessions."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

from backend.genie.approval import Decision
from backend.genie.conversation import Conversation


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, tzinfo=UTC)
        self.chat = Conversation(b"account", "thread")
        self.quote = {
            "revision": 3,
            "total_paise": 200200,
            "expires_at": self.now + timedelta(minutes=5),
        }
        self.prompt = self.preview()

    def preview(self):
        return self.chat.preview(
            self.chat.invalidate(), confirmation_id="private-preview", **self.quote
        )

    def reply(self, **changes):
        params = {
            "session_key": b"account",
            "conversation_id": "thread",
            "text": "yes",
            "now": self.now,
            "current_revision": 3,
            "reply_to": self.prompt,
        }
        return self.chat.reply(**(params | changes))

    def challenge(self, turn):
        return self.chat.challenge(turn, extra_id="private-extra", **self.quote)

    def test_concurrent_yes(self):
        barrier = Barrier(8, timeout=10)

        def worker(_):
            barrier.wait()
            return self.reply()

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(worker, range(8)))
        self.assertEqual(sum(r.decision is Decision.SUBMIT for r in results), 1)
        self.assertEqual(sum(r.claimed is not None for r in results), 1)

    def test_other_session_and_thread(self):
        for wrong in (
            {"session_key": b"other"},
            {"conversation_id": "elsewhere"},
            {"reply_to": "stale"},
        ):
            self.assertEqual(self.reply(**wrong).decision, Decision.UNRELATED)
        self.assertEqual(self.reply().decision, Decision.SUBMIT)

    def test_decline_consumes(self):
        self.assertEqual(self.reply(text="no").decision, Decision.DECLINE)
        self.assertIsNone(self.reply().claimed)

    def test_edit_consumes(self):
        self.assertEqual(
            self.reply(text="yes, make it two").decision, Decision.RECONSIDER
        )
        self.assertIsNone(self.reply().claimed)

    def test_revision_changed(self):
        self.assertEqual(self.reply(current_revision=4).decision, Decision.RECONSIDER)
        self.assertIsNone(self.reply().claimed)

    def test_expiry_consumes(self):
        self.assertEqual(
            self.reply(now=self.quote["expires_at"]).decision, Decision.EXPIRED
        )
        self.assertIsNone(self.reply().claimed)

    def test_delayed_preview(self):
        old = self.chat.invalidate()
        new = self.preview()
        with self.assertRaises(ValueError):
            self.chat.preview(old, confirmation_id="old", **self.quote)
        self.assertIsNone(self.reply().claimed)
        self.assertIsNotNone(self.reply(reply_to=new).claimed)

    def test_second_reply_required(self):
        first = self.reply()
        second = self.challenge(first)
        self.assertNotEqual(second, self.prompt)
        self.assertIsNone(self.reply().claimed)
        with self.assertRaises(ValueError):
            self.challenge(first)
        approved = self.reply(reply_to=second, text="haan")
        self.assertEqual(approved.claimed.extra_confirmation_id, "private-extra")
        self.assertIsNone(self.reply(reply_to=second).claimed)
        self.assertNotIn("private", repr(approved))

    def test_late_challenge(self):
        first = self.reply()
        new = self.preview()
        with self.assertRaises(ValueError):
            self.challenge(first)
        self.chat.finish(first)
        self.assertIsNotNone(self.reply(reply_to=new).claimed)

    def test_completed_turn(self):
        first = self.reply()
        self.chat.finish(first)
        with self.assertRaises(ValueError):
            self.challenge(first)
        self.assertIsNone(self.reply().claimed)

    def test_mismatched_challenge(self):
        first = self.reply()
        with self.assertRaises(ValueError):
            self.chat.challenge(
                first, extra_id="new", **(self.quote | {"total_paise": 1})
            )
        with self.assertRaises(ValueError):
            self.challenge(first)
