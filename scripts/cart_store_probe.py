"""Run against the seeded disposable database only."""

import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from backend.commerce import identity_store as store
from backend.commerce.cart import CartEdit, CartViolation
from backend.commerce.cart_store import InvalidSession, cart_state
from backend.commerce.models import EvalProfile, UserProfile


def account(city="Bengaluru"):
    with store.db_connection() as db:
        profile = EvalProfile(city=city, diet="jain", allergens=["peanut"], budget=500)
        uid = store.create_user(db, profile, evaluation=True)
        return store.issue_session(db, uid, evaluation=True)


def add(dish="D0005", quantity=1):
    return CartEdit(action="add", dish_id=dish, quantity=quantity)


class CartPersistence(unittest.TestCase):
    def setUp(self):
        self.token = account()

    def test_persistence_and_edits(self):
        self.assertEqual(cart_state(self.token).revision, 0)
        state = cart_state(self.token, add(quantity=2))
        self.assertEqual(state, cart_state(self.token))
        self.assertEqual(state.totals.total_paise, 57200)
        self.assertTrue(state.totals.over_budget)
        change = CartEdit(action="set", dish_id="D0005", quantity=7)
        state = cart_state(self.token, change, expected_revision=1)
        self.assertTrue(state.totals.requires_extra_confirmation)
        self.assertEqual(state.revision, 2)
        self.assertEqual(state, cart_state(self.token, change))
        remove = CartEdit(action="remove", dish_id="D0005")
        self.assertEqual(cart_state(self.token, remove).quantities, {})
        cart_state(self.token, add())
        self.assertEqual(cart_state(self.token, CartEdit(action="clear")).revision, 5)

    def test_rejections(self):
        before = cart_state(self.token, add())
        for dish, reason in (
            ("D0301", "restaurant_closed"),
            ("D0010", "allergen_conflict"),
            ("D0002", "diet_conflict"),
            ("D0001", "diet_conflict"),
            ("D9999", "unknown_dish"),
        ):
            with self.subTest(dish=dish):
                with self.assertRaisesRegex(CartViolation, reason):
                    cart_state(self.token, add(dish))
                self.assertEqual(cart_state(self.token), before)
        with self.assertRaisesRegex(CartViolation, "wrong_city"):
            cart_state(account("Delhi"), add())

    def test_sessions(self):
        cart_state(self.token, add())
        self.assertEqual(cart_state(account()).quantities, {})
        with store.db_connection() as db:
            store.revoke(db, self.token)
        for token in (self.token, "invalid"):
            with self.assertRaises(InvalidSession):
                cart_state(token, add())

    def test_profile_change(self):
        profile = UserProfile(
            city="Bengaluru",
            address="Test",
            latitude=12.97,
            longitude=77.59,
            diet="veg",
            allergens=[],
            budget=500,
        )
        with store.db_connection() as db:
            uid = store.create_user(
                db,
                profile,
                email="cart-test@example.com",
                password_hash="$argon2id$synthetic",
            )
            token = store.issue_session(db, uid)
        cart_state(token, add("D0010"))
        with store.db_connection() as db:
            store.session_user(db, token)
            store.set_profile(
                db, uid, profile.model_copy(update={"allergens": ["peanut"]})
            )
        state = cart_state(token)
        self.assertEqual(state.blocked_reason, "allergen_conflict")
        self.assertIsNone(state.totals)
        with self.assertRaisesRegex(CartViolation, "allergen_conflict"):
            cart_state(token, add())
        self.assertEqual(cart_state(token, CartEdit(action="clear")).quantities, {})

    def test_profile_update_blocks_pending_add(self):
        profile = UserProfile(
            city="Bengaluru",
            address="Test",
            latitude=12.97,
            longitude=77.59,
            diet="veg",
            allergens=[],
            budget=500,
        )
        with store.db_connection() as db:
            uid = store.create_user(
                db,
                profile,
                email="profile-race@example.com",
                password_hash="$argon2id$synthetic",
            )
            token = store.issue_session(db, uid)
        before = cart_state(token)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with store.db_connection() as writer:
                store.session_user(writer, token)
                store.set_profile(
                    writer, uid, profile.model_copy(update={"allergens": ["peanut"]})
                )
                pending = pool.submit(cart_state, token, add("D0010"))
                deadline = time.monotonic() + 2.5
                while time.monotonic() < deadline:
                    waiting = writer.execute("""SELECT EXISTS (
                        SELECT FROM pg_stat_activity
                        WHERE usename=current_user AND pid<>pg_backend_pid()
                        AND pg_backend_pid()=ANY(pg_blocking_pids(pid))
                    ) AS waiting""").fetchone()["waiting"]
                    if waiting:
                        break
                    writer.execute("SELECT pg_stat_clear_snapshot()")
                    time.sleep(0.02)
                else:
                    self.fail("No cart transaction waited for the profile update")
            with self.assertRaisesRegex(CartViolation, "allergen_conflict"):
                pending.result(timeout=10)
        self.assertEqual(cart_state(token), before)

    def race(self, count, expected=None):
        barrier = Barrier(count, timeout=15)

        def worker():
            barrier.wait()
            try:
                return cart_state(
                    self.token, add(), expected_revision=expected
                ).revision
            except CartViolation as exc:
                return str(exc)

        with ThreadPoolExecutor(max_workers=count) as pool:
            futures = [pool.submit(worker) for _ in range(count)]
            return [f.result(timeout=30) for f in futures]

    def test_concurrent_first_adds(self):
        self.assertCountEqual(self.race(6), range(1, 7))
        self.assertEqual(cart_state(self.token).quantities, {"D0005": 6})

    def test_revision_race(self):
        self.assertCountEqual(self.race(2, 0), [1, "stale_revision"])
        self.assertEqual(cart_state(self.token).quantities, {"D0005": 1})

    def test_quantity_race(self):
        cart_state(self.token, add(quantity=98))
        self.assertCountEqual(self.race(2), [2, "quantity_limit"])
        self.assertEqual(cart_state(self.token).quantities, {"D0005": 99})


if __name__ == "__main__":
    unittest.main(verbosity=2)
