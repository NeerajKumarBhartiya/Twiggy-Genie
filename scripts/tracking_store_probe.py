"""Integration checks in the disposable commerce database."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from backend.commerce import identity_store as store
from backend.commerce.cart import CartViolation
from backend.commerce.cart_store import InvalidSession
from backend.commerce.order_store import Placement, place_order
from backend.commerce.tracking_store import latest_order_id, order_state, order_history
from scripts.order_store_probe import account, prepare


class Tracking(unittest.TestCase):
    def setUp(self):
        self.token = account()
        preview = prepare(self.token)
        self.order = place_order(
            self.token,
            Placement(confirmation_id=preview.confirmation_id, confirmed=True),
        )
        self.key = self.order.order_id

    def test_track(self):
        state = order_state(self.token, self.key)
        self.assertEqual(state.quote, self.order.quote)
        self.assertEqual(state.placed_at, self.order.placed_at)
        self.assertTrue(state.cancellable)

    def test_owner(self):
        other = account()
        self.assertEqual(latest_order_id(self.token), str(self.key))
        self.assertIsNone(latest_order_id(other))
        self.assertEqual(order_history(other), [])
        history = order_history(self.token)
        self.assertEqual(len(history), 1)
        self.assertIn(self.order.quote.deliveries[0].items[0].name, history[0])
        self.assertNotIn(str(self.key), history[0])
        for cancel in (True, False):
            with self.assertRaisesRegex(CartViolation, "order_not_found"):
                order_state(other, self.key, cancel=cancel)
            with self.assertRaisesRegex(CartViolation, "order_not_found"):
                order_state(self.token, uuid4(), cancel=cancel)
        self.assertIsNone(order_state(self.token, self.key).cancelled_at)

    def test_logout(self):
        with store.db_connection() as db:
            store.session_user(db, self.token)
            store.revoke(db, self.token)
        for cancel in (True, False):
            with self.assertRaises(InvalidSession):
                order_state(self.token, self.key, cancel=cancel)

    def test_cancel(self):
        state = order_state(self.token, self.key, cancel=True)
        self.assertEqual(state.status, "CANCELLED")
        self.assertFalse(state.cancellable)
        self.assertIsNone(state.next_change_at)
        self.assertEqual(state, order_state(self.token, self.key))
        with self.assertRaisesRegex(CartViolation, "already_cancelled"):
            order_state(self.token, self.key, cancel=True)

    def test_race(self):
        barrier = Barrier(2, timeout=10)

        def attempt():
            barrier.wait()
            try:
                return order_state(self.token, self.key, cancel=True).status
            except CartViolation as exc:
                return str(exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(attempt) for _ in range(2)]
            self.assertCountEqual(
                [job.result(timeout=20) for job in jobs],
                ["CANCELLED", "already_cancelled"],
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
