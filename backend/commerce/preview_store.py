"""Session-bound order previews. Always lock profile, cart, then preview."""

import hashlib
import json
from datetime import datetime

from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from backend.commerce import identity_store
from backend.commerce.auth import digest_token, new_token
from backend.commerce.cart import CartViolation
from backend.commerce.cart_store import InvalidSession
from backend.commerce.models import UserProfile
from backend.commerce.preview import (
    CheckoutItem,
    CheckoutLimits,
    CheckoutQuote,
    build_quote,
)

PREVIEW_SECONDS = 300


class OrderPreview(BaseModel):
    confirmation_id: str = Field(repr=False)
    expires_at: datetime
    quote: CheckoutQuote


def lock_checkout(db, token):
    user = identity_store.session_user(db, token)
    if not user:
        raise InvalidSession
    uid = user["id"]
    db.execute(
        "SELECT user_id FROM commerce.profiles WHERE user_id=%s FOR SHARE", (uid,)
    )
    cart = db.execute(
        "SELECT revision FROM commerce.carts WHERE user_id=%s FOR UPDATE", (uid,)
    ).fetchone()
    if not cart:
        raise CartViolation("empty_cart")
    return uid, cart["revision"]


def current_quote(db, uid, revision, limits):
    row = identity_store.get_profile(db, uid)
    profile = UserProfile.model_validate(
        {key: row[key] for key in UserProfile.model_fields}
    )
    rows = db.execute(
        """SELECT c.quantity,d.id AS dish_id,d.name,d.price_paise,d.veg_type,
            d.jain_friendly,d.prep_minutes,r.id AS restaurant_id,r.name AS restaurant_name,
            r.city,r.is_open,r.lat,r.lng,
            ARRAY(SELECT a.allergen FROM catalogue.dish_allergens a
                  WHERE a.dish_id=d.id ORDER BY a.allergen) AS allergens
        FROM commerce.cart_items c
        JOIN catalogue.dishes d ON d.id=c.dish_id
        JOIN catalogue.restaurants r ON r.id=d.restaurant_id
        WHERE c.user_id=%s ORDER BY c.dish_id""",
        (uid,),
    )
    quantities = {}
    items = {}
    for line in rows:
        key = line["dish_id"]
        quantities[key] = line.pop("quantity")
        items[key] = CheckoutItem.model_validate(line)
    quote = build_quote(quantities, items, profile, revision=revision, limits=limits)
    snapshot = {
        "profile": profile.model_dump(),
        "quote": quote.model_dump(),
        "items": [item.model_dump() for item in items.values()],
    }
    encoded = json.dumps(
        snapshot, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    return quote, hashlib.sha256(encoded).digest()


def issue_preview(token: str, limits: CheckoutLimits) -> OrderPreview:
    with identity_store.db_connection() as db:
        uid, revision = lock_checkout(db, token)
        quote, snapshot = current_quote(db, uid, revision, limits)
        confirmation = new_token()
        result = db.execute(
            """INSERT INTO commerce.order_previews
            (user_id,confirmation_digest,session_digest,snapshot_digest,limits,expires_at)
            VALUES (%s,%s,%s,%s,%s,clock_timestamp()+make_interval(secs => %s))
            ON CONFLICT (user_id) DO UPDATE SET
                confirmation_digest=excluded.confirmation_digest,
                session_digest=excluded.session_digest,
                snapshot_digest=excluded.snapshot_digest,
                limits=excluded.limits,expires_at=excluded.expires_at
            RETURNING expires_at""",
            (
                uid,
                digest_token(confirmation),
                digest_token(token),
                snapshot,
                Jsonb(limits.model_dump()),
                PREVIEW_SECONDS,
            ),
        ).fetchone()
        return OrderPreview(
            confirmation_id=confirmation, expires_at=result["expires_at"], quote=quote
        )


def validate_preview(db, token: str, confirmation_id: str):
    """Validate inside the caller's transaction. This does not place an order."""
    digest = digest_token(confirmation_id)
    if digest is None:
        raise CartViolation("invalid_confirmation")
    uid, revision = lock_checkout(db, token)
    row = db.execute(
        """SELECT snapshot_digest,limits FROM commerce.order_previews
        WHERE user_id=%s AND session_digest=%s AND confirmation_digest=%s
        AND expires_at>clock_timestamp() FOR UPDATE""",
        (uid, digest_token(token), digest),
    ).fetchone()
    if not row:
        raise CartViolation("invalid_confirmation")
    quote, snapshot = current_quote(
        db, uid, revision, CheckoutLimits.model_validate(row["limits"])
    )
    if snapshot != bytes(row["snapshot_digest"]):
        raise CartViolation("stale_confirmation")
    return uid, quote
