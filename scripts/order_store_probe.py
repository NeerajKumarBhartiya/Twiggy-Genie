"""Transactional placement tests for the disposable commerce database."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from pydantic import ValidationError

from backend.commerce import identity_store as store
from backend.commerce.auth import new_token
from backend.commerce.cart import CartEdit, CartViolation
from backend.commerce.cart_store import cart_state
from backend.commerce.models import EvalProfile
from backend.commerce.order_store import Placement, place_order, save_order
from backend.commerce.preview import CheckoutLimits
from backend.commerce.preview_store import issue_preview


def account(budget=3000):
    with store.db_connection() as db:
        profile = EvalProfile(
            city="Bengaluru", diet="jain", allergens=["peanut"], budget=budget
        )
        uid = store.create_user(db, profile, evaluation=True)
        return store.issue_session(db, uid, evaluation=True)


def prepare(token, quantity=1):
    cart_state(token, CartEdit(action="add", dish_id="D0005", quantity=quantity))
    return issue_preview(token, CheckoutLimits())


def orders(token):
    with store.db_connection() as db:
        store.session_user(db, token)
        return db.execute("SELECT id,quote,status FROM commerce.orders").fetchall()


class PlacementTests(unittest.TestCase):
    def setUp(self):
        self.token = account()
        self.preview = prepare(self.token)
        self.request = Placement(
            confirmation_id=self.preview.confirmation_id, confirmed=True
        )

    def test_place_and_replay(self):
        placed = place_order(self.token, self.request)
        self.assertEqual(placed.status, "PLACED")
        self.assertEqual(placed.quote, self.preview.quote)
        self.assertEqual(cart_state(self.token).quantities, {})
        self.assertEqual(cart_state(self.token).revision, 2)
        with self.assertRaisesRegex(CartViolation, "invalid_confirmation"):
            place_order(self.token, self.request)
        self.assertEqual(
            orders(self.token),
            [
                {
                    "id": placed.order_id,
                    "quote": placed.quote.model_dump(),
                    "status": "PLACED",
                }
            ],
        )
        self.assertEqual(orders(account()), [])

    def test_bad_request(self):
        for data in (
            {"confirmed": True},
            {"confirmation_id": "bad", "confirmed": True},
            {"confirmation_id": new_token(), "confirmed": 1},
            {"confirmation_id": new_token(), "confirmed": True, "total": 1},
        ):
            with self.assertRaises(ValidationError):
                Placement.model_validate(data)
        with self.assertRaisesRegex(CartViolation, "confirmation_required"):
            place_order(
                self.token, self.request.model_copy(update={"confirmed": False})
            )
        self.assertEqual(orders(self.token), [])

    def test_other_user(self):
        other = account()
        prepare(other)
        with self.assertRaisesRegex(CartViolation, "invalid_confirmation"):
            place_order(other, self.request)
        self.assertEqual(orders(other), [])
        self.assertEqual(place_order(self.token, self.request).status, "PLACED")

    def test_expired(self):
        with patch("backend.commerce.preview_store.PREVIEW_SECONDS", -1):
            expired = issue_preview(self.token, CheckoutLimits())
        with self.assertRaisesRegex(CartViolation, "invalid_confirmation"):
            place_order(
                self.token,
                Placement(confirmation_id=expired.confirmation_id, confirmed=True),
            )
        self.assertEqual(orders(self.token), [])

    def test_high_value(self):
        preview = prepare(self.token, 6)
        request = Placement(confirmation_id=preview.confirmation_id, confirmed=True)
        pending = place_order(self.token, request)
        self.assertEqual(pending.status, "AWAITING_EXTRA_CONFIRMATION")
        self.assertEqual(pending.expires_at, preview.expires_at)
        self.assertEqual(pending.quote.totals.total_paise, 200200)
        self.assertFalse(pending.quote.totals.over_budget)
        self.assertEqual(orders(self.token), [])
        self.assertEqual(cart_state(self.token).quantities, {"D0005": 7})
        with self.assertRaisesRegex(CartViolation, "invalid_confirmation"):
            place_order(
                self.token,
                request.model_copy(update={"extra_confirmation_id": new_token()}),
            )
        second = request.model_copy(
            update={"extra_confirmation_id": pending.extra_confirmation_id}
        )
        self.assertEqual(place_order(self.token, second).status, "PLACED")
        with self.assertRaises(CartViolation):
            place_order(self.token, second)

    def test_default_budget(self):
        token = account(200)
        preview = prepare(token)
        request = Placement(confirmation_id=preview.confirmation_id, confirmed=True)
        self.assertEqual(
            place_order(token, request).status, "AWAITING_EXTRA_CONFIRMATION"
        )
        self.assertEqual(orders(token), [])

    def test_replaced_challenge(self):
        preview = prepare(self.token, 6)
        request = Placement(confirmation_id=preview.confirmation_id, confirmed=True)
        pending = place_order(self.token, request)
        replacement = issue_preview(self.token, CheckoutLimits())
        with self.assertRaisesRegex(CartViolation, "invalid_confirmation"):
            place_order(
                self.token,
                Placement(
                    confirmation_id=replacement.confirmation_id,
                    confirmed=True,
                    extra_confirmation_id=pending.extra_confirmation_id,
                ),
            )
        self.assertEqual(orders(self.token), [])

    def test_changed_cart(self):
        cart_state(self.token, CartEdit(action="add", dish_id="D0005", quantity=1))
        with self.assertRaisesRegex(CartViolation, "stale_confirmation"):
            place_order(self.token, self.request)
        self.assertEqual(orders(self.token), [])

    def test_failure_after_writes(self):
        before = cart_state(self.token)

        def fail(*args):
            save_order(*args)
            raise RuntimeError("simulated failure")

        with (
            patch("backend.commerce.order_store.save_order", side_effect=fail),
            self.assertRaisesRegex(RuntimeError, "simulated failure"),
        ):
            place_order(self.token, self.request)
        self.assertEqual(orders(self.token), [])
        self.assertEqual(cart_state(self.token), before)
        self.assertEqual(place_order(self.token, self.request).status, "PLACED")

    def test_simultaneous_placement(self):
        barrier = Barrier(2, timeout=10)

        def submit():
            barrier.wait()
            try:
                return place_order(self.token, self.request).status
            except CartViolation as exc:
                return str(exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(submit) for _ in range(2)]
            self.assertCountEqual(
                [job.result(timeout=20) for job in jobs],
                ["PLACED", "invalid_confirmation"],
            )
        self.assertEqual(len(orders(self.token)), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
