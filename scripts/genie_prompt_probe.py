"""Run only in a disposable commerce database."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

from backend.commerce import identity_store as store
from backend.commerce.cart_store import InvalidSession
from backend.commerce.models import EvalProfile
from backend.genie.prompt_store import _session, begin, consume, publish


def main():
    profile = EvalProfile(city="Bengaluru", diet="veg", allergens=[], budget=500)
    with store.db_connection() as db:
        uid = store.create_user(db, profile, evaluation=True)
        first = store.issue_session(db, uid, evaluation=True)
        second = store.issue_session(db, uid, evaluation=True)
    chat = uuid4()
    key = secrets.token_urlsafe(24)
    end = datetime.now(UTC) + timedelta(minutes=4)
    old = begin(first, chat)
    current = begin(first, chat)
    assert not publish(first, chat, old, key, end)
    assert not publish(first, chat, current, key, end - timedelta(minutes=10))
    assert publish(first, chat, current, key, end)
    assert not publish(first, chat, current, key, end)
    with _session(second) as (db, _):
        assert not db.execute("SELECT 1 FROM commerce.genie_prompts").fetchone()
    assert not consume(second, chat, current, key)
    assert not consume(first, uuid4(), current, key)
    assert not consume(first, chat, current, "incorrect")
    print("PASS: Session, conversation, generation and expiry checks")
    barrier = Barrier(8, timeout=15)

    def race(_):
        barrier.wait()
        return consume(first, chat, current, key)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(race, range(8)))
    assert results.count(True) == 1 and results.count(False) == 7
    assert not consume(first, chat, current, key)
    assert not publish(first, chat, current, key, end)
    print("PASS: Eight PostgreSQL claim attempts, exactly one winner")
    pending = begin(first, chat)
    assert publish(first, chat, pending, key, end)
    with store.db_connection() as db:
        store.revoke(db, first)
    try:
        consume(first, chat, pending, key)
    except InvalidSession:
        pass
    else:
        raise AssertionError("Revoked session accepted")
    assert begin(second, chat) == 1
    print("PASS: Revocation and independent session state")


if __name__ == "__main__":
    main()
