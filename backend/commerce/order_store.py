"""Place a quoted order and empty the same cart in one transaction."""

from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from backend.commerce import identity_store
from backend.commerce.auth import digest_token, new_token
from backend.commerce.cart import CartViolation
from backend.commerce.cart_store import InvalidSession
from backend.commerce.preview import CheckoutQuote
from backend.commerce.preview_store import validate_preview


class Placement(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    confirmation_id: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$", repr=False)
    confirmed: bool
    extra_confirmation_id: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9_-]{43}$", repr=False
    )


class AdditionalConfirmation(BaseModel):
    status: Literal["AWAITING_EXTRA_CONFIRMATION"] = "AWAITING_EXTRA_CONFIRMATION"
    extra_confirmation_id: str = Field(repr=False)
    expires_at: datetime
    quote: CheckoutQuote


class PlacedOrder(BaseModel):
    status: Literal["PLACED"] = "PLACED"
    order_id: UUID
    placed_at: datetime
    quote: CheckoutQuote


def save_order(db, uid, digest, quote):
    profile = identity_store.get_profile(db, uid)
    address = {
        key: profile[key]
        for key in ("city", "address", "latitude", "longitude", "location_is_simulated")
    }
    order_id = uuid4()
    saved = db.execute(
        """INSERT INTO commerce.orders
        (id,user_id,cart_revision,confirmation_digest,quote,delivery_address)
        VALUES (%s,%s,%s,%s,%s,%s) RETURNING placed_at""",
        (
            order_id,
            uid,
            quote.revision,
            digest,
            Jsonb(quote.model_dump()),
            Jsonb(address),
        ),
    ).fetchone()
    db.execute("DELETE FROM commerce.cart_items WHERE user_id=%s", (uid,))
    changed = db.execute(
        """UPDATE commerce.carts SET revision=revision+1,updated_at=clock_timestamp()
        WHERE user_id=%s AND revision=%s""",
        (uid, quote.revision),
    )
    if changed.rowcount != 1:
        raise CartViolation("stale_revision")
    return PlacedOrder(order_id=order_id, placed_at=saved["placed_at"], quote=quote)


def place_order(token: str, request: Placement) -> PlacedOrder | AdditionalConfirmation:
    with identity_store.db_connection() as db:
        if not request.confirmed:
            if not identity_store.session_user(db, token):
                raise InvalidSession
            raise CartViolation("confirmation_required")
        uid, quote = validate_preview(db, token, request.confirmation_id)
        digest = digest_token(request.confirmation_id)
        session = digest_token(token)
        active = db.execute(
            """SELECT user_id FROM commerce.sessions WHERE user_id=%s
            AND token_digest=%s AND revoked_at IS NULL AND expires_at>clock_timestamp()
            FOR SHARE""",
            (uid, session),
        ).fetchone()
        if not active:
            raise InvalidSession
        extra = quote.totals.requires_extra_confirmation or quote.totals.over_budget
        if extra and request.extra_confirmation_id is None:
            challenge = new_token()
            row = db.execute(
                """UPDATE commerce.order_previews
                SET challenge_for=confirmation_digest,challenge_digest=%s
                WHERE user_id=%s AND confirmation_digest=%s AND expires_at>clock_timestamp()
                RETURNING expires_at""",
                (digest_token(challenge), uid, digest),
            ).fetchone()
            if not row:
                raise CartViolation("invalid_confirmation")
            return AdditionalConfirmation(
                extra_confirmation_id=challenge,
                expires_at=row["expires_at"],
                quote=quote,
            )
        if not extra and request.extra_confirmation_id is not None:
            raise CartViolation("unexpected_extra_confirmation")
        proof = digest_token(request.extra_confirmation_id) if extra else None
        consumed = db.execute(
            """DELETE FROM commerce.order_previews
            WHERE user_id=%s AND confirmation_digest=%s AND session_digest=%s
              AND expires_at>clock_timestamp()
              AND (NOT %s OR (challenge_for=confirmation_digest AND challenge_digest=%s))
            RETURNING user_id""",
            (uid, digest, session, extra, proof),
        ).fetchone()
        if not consumed:
            raise CartViolation("invalid_confirmation")
        return save_order(db, uid, digest, quote)
