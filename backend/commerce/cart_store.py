"""Transactional cart access for authenticated sessions."""

from pydantic import BaseModel, Field

from backend.commerce import identity_store
from backend.commerce.cart import (
    CartEdit,
    CartTotals,
    CartViolation,
    CatalogueItem,
    apply_edit,
    quote_cart,
)
from backend.commerce.models import UserProfile


class InvalidSession(Exception):
    """The bearer session is missing, revoked or expired."""


class CartState(BaseModel):
    revision: int
    quantities: dict[str, int]
    unit_prices: dict[str, int] = Field(default_factory=dict)
    names: dict[str, str] = Field(default_factory=dict)
    totals: CartTotals | None
    blocked_reason: str | None


def catalogue_items(db, quantities):
    if not quantities:
        return {}
    rows = db.execute(
        """SELECT d.id AS dish_id, r.city, r.is_open, d.veg_type,
                  d.jain_friendly, d.price_paise,
                  ARRAY(SELECT a.allergen FROM catalogue.dish_allergens a
                        WHERE a.dish_id=d.id ORDER BY a.allergen) AS allergens
           FROM catalogue.dishes d JOIN catalogue.restaurants r ON r.id=d.restaurant_id
           WHERE d.id = ANY(%s::text[])""",
        (list(quantities),),
    )
    return {row["dish_id"]: CatalogueItem.model_validate(row) for row in rows}


def cart_state(
    token: str, edit: CartEdit | None = None, *, expected_revision: int | None = None
) -> CartState:
    """Serialize edits per account and check current eligibility before writing."""
    with identity_store.db_connection() as db:
        user = identity_store.session_user(db, token)
        if not user:
            raise InvalidSession
        uid = user["id"]
        # A profile update takes a conflicting lock before replacing allergens.
        db.execute(
            "SELECT user_id FROM commerce.profiles WHERE user_id=%s FOR SHARE", (uid,)
        )
        row = identity_store.get_profile(db, uid)
        profile = UserProfile.model_validate(
            {k: row[k] for k in UserProfile.model_fields}
        )
        if edit is not None:
            db.execute(
                "INSERT INTO commerce.carts(user_id) VALUES (%s) ON CONFLICT (user_id) DO NOTHING",
                (uid,),
            )
        cart = db.execute(
            "SELECT revision FROM commerce.carts WHERE user_id=%s FOR UPDATE", (uid,)
        ).fetchone()
        revision = cart["revision"] if cart else 0
        if expected_revision is not None and expected_revision != revision:
            raise CartViolation("stale_revision")
        current = {}
        if cart:
            current = {
                r["dish_id"]: r["quantity"]
                for r in db.execute(
                    "SELECT dish_id,quantity FROM commerce.cart_items WHERE user_id=%s ORDER BY dish_id",
                    (uid,),
                )
            }
        proposed = apply_edit(current, edit) if edit is not None else current
        items = catalogue_items(db, proposed)
        blocked = None
        try:
            # The cart displays merchandise only. Checkout must include final fees.
            totals = quote_cart(proposed, items, profile, fees_paise=0)
        except CartViolation as exc:
            # Allow removal even when several existing items have become invalid.
            if edit is not None and edit.action not in ("remove", "clear"):
                raise
            blocked = str(exc)
            totals = None
        if proposed != current:
            for key in current.keys() - proposed.keys():
                db.execute(
                    "DELETE FROM commerce.cart_items WHERE user_id=%s AND dish_id=%s",
                    (uid, key),
                )
            for key, quantity in proposed.items():
                if current.get(key) != quantity:
                    db.execute(
                        """INSERT INTO commerce.cart_items(user_id,dish_id,quantity)
                        VALUES (%s,%s,%s) ON CONFLICT (user_id,dish_id)
                        DO UPDATE SET quantity=excluded.quantity""",
                        (uid, key, quantity),
                    )
            revision = db.execute(
                """UPDATE commerce.carts SET revision=revision+1,
                updated_at=clock_timestamp() WHERE user_id=%s RETURNING revision""",
                (uid,),
            ).fetchone()["revision"]
        names = {}
        if proposed:
            names = {row["id"]: row["name"] for row in db.execute(
                "SELECT id,name FROM catalogue.dishes WHERE id=ANY(%s::text[])",
                (list(proposed),),
            )}
        return CartState(
            names=names,
            unit_prices={key: item.price_paise for key, item in items.items()},
            revision=revision,
            quantities=proposed,
            totals=totals,
            blocked_reason=blocked,
        )
