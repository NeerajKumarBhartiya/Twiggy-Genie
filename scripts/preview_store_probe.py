"""Order preview integration tests for the disposable commerce database."""

import unittest
from unittest.mock import patch

from backend.commerce import identity_store as store
from backend.commerce.auth import digest_token
from backend.commerce.cart import CartEdit, CartViolation
from backend.commerce.cart_store import InvalidSession, cart_state
from backend.commerce.models import EvalProfile
from backend.commerce.preview import CheckoutLimits
from backend.commerce.preview_store import issue_preview, validate_preview


def account():
    with store.db_connection() as db:
        profile = EvalProfile(
            city="Bengaluru", diet="jain", allergens=["peanut"], budget=500
        )
        uid = store.create_user(db, profile, evaluation=True)
        return store.issue_session(db, uid, evaluation=True)


def validate(token, confirmation):
    with store.db_connection() as db:
        return validate_preview(db, token, confirmation)[1]


class PreviewStore(unittest.TestCase):
    def setUp(self):
        self.token = account()
        self.add = CartEdit(action="add", dish_id="D0005", quantity=1)
        cart_state(self.token, self.add)
        self.limits = CheckoutLimits(max_total_paise=100000)

    def test_round_trip(self):
        preview = issue_preview(self.token, self.limits)
        self.assertEqual(preview.quote.totals.total_paise, 28600)
        self.assertEqual(validate(self.token, preview.confirmation_id), preview.quote)
        with store.db_connection() as db:
            store.session_user(db, self.token)
            row = db.execute(
                "SELECT confirmation_digest,expires_at FROM commerce.order_previews"
            ).fetchone()
            self.assertTrue(
                bytes(row["confirmation_digest"])
                == digest_token(preview.confirmation_id)
            )
            self.assertEqual(row["expires_at"], preview.expires_at)

    def test_replacement(self):
        old = issue_preview(self.token, self.limits)
        new = issue_preview(self.token, self.limits)
        for key in (old.confirmation_id, "invalid"):
            with self.assertRaisesRegex(CartViolation, "invalid_confirmation"):
                validate(self.token, key)
        self.assertEqual(validate(self.token, new.confirmation_id), new.quote)

    def test_other_user(self):
        first = issue_preview(self.token, self.limits)
        other = account()
        cart_state(other, self.add)
        issue_preview(other, self.limits)
        with self.assertRaisesRegex(CartViolation, "invalid_confirmation"):
            validate(other, first.confirmation_id)
        with store.db_connection() as db:
            store.session_user(db, other)
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM commerce.order_previews"
                ).fetchone()["n"],
                1,
            )

    def test_other_session(self):
        preview = issue_preview(self.token, self.limits)
        with store.db_connection() as db:
            uid = store.session_user(db, self.token)["id"]
            other = store.issue_session(db, uid, evaluation=True)
        with self.assertRaisesRegex(CartViolation, "invalid_confirmation"):
            validate(other, preview.confirmation_id)

    def test_expiry(self):
        with patch("backend.commerce.preview_store.PREVIEW_SECONDS", -1):
            expired = issue_preview(self.token, self.limits)
        with self.assertRaisesRegex(CartViolation, "invalid_confirmation"):
            validate(self.token, expired.confirmation_id)

    def test_revocation(self):
        preview = issue_preview(self.token, self.limits)
        with store.db_connection() as db:
            store.revoke(db, self.token)
        with self.assertRaises(InvalidSession):
            validate(self.token, preview.confirmation_id)

    def test_changed_cart(self):
        preview = issue_preview(self.token, self.limits)
        cart_state(self.token, self.add)
        cart_state(self.token, CartEdit(action="set", dish_id="D0005", quantity=1))
        with self.assertRaisesRegex(CartViolation, "stale_confirmation"):
            validate(self.token, preview.confirmation_id)

    def test_changed_budget(self):
        preview = issue_preview(self.token, self.limits)
        with store.db_connection() as db:
            uid = store.session_user(db, self.token)["id"]
            db.execute(
                "UPDATE commerce.profiles SET budget_paise=40000 WHERE user_id=%s",
                (uid,),
            )
        with self.assertRaisesRegex(CartViolation, "stale_confirmation"):
            validate(self.token, preview.confirmation_id)

    def test_limits_and_empty(self):
        with self.assertRaisesRegex(CartViolation, "total_limit_exceeded"):
            issue_preview(self.token, CheckoutLimits(max_total_paise=28599))
        cart_state(self.token, CartEdit(action="clear"))
        with self.assertRaisesRegex(CartViolation, "empty_cart"):
            issue_preview(self.token, self.limits)


if __name__ == "__main__":
    unittest.main(verbosity=2)
