"""Owner-scoped tracking with a database-enforced cancellation deadline."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from backend.commerce import identity_store as store
from backend.commerce.cart import CartViolation
from backend.commerce.cart_store import InvalidSession
from backend.commerce.lifecycle import Status, progress
from backend.commerce.preview import CheckoutQuote


class OrderState(BaseModel):
    order_id: UUID
    placed_at: datetime
    cancelled_at: datetime | None
    status: Status
    cancellable: bool
    next_change_at: datetime | None
    quote: CheckoutQuote


def order_state(token: str, order_id: UUID, *, cancel: bool = False) -> OrderState:
    with store.db_connection() as db:
        user = store.session_user(db, token)
        if not user:
            raise InvalidSession
        params = (order_id, user["id"])
        sql = """SELECT placed_at,cancelled_at,quote FROM commerce.orders
                 WHERE id=%s AND user_id=%s"""
        row = db.execute(sql + (" FOR UPDATE" if cancel else ""), params).fetchone()
        if not row:
            raise CartViolation("order_not_found")
        if cancel:
            if not store.session_user(db, token):
                raise InvalidSession
            if row["cancelled_at"] is not None:
                raise CartViolation("already_cancelled")
            saved = db.execute(
                """UPDATE commerce.orders SET status='CANCELLED'
                WHERE id=%s AND user_id=%s RETURNING cancelled_at""",
                params,
            ).fetchone()
            if not saved:
                raise CartViolation("cancellation_closed")
            row["cancelled_at"] = saved["cancelled_at"]
        now = db.execute("SELECT clock_timestamp() AS observed").fetchone()["observed"]
        state = progress(row["placed_at"], now, cancelled_at=row["cancelled_at"])
        return OrderState(
            order_id=order_id,
            status=state.status,
            cancellable=state.cancellable,
            next_change_at=state.next_change_at,
            **row,
        )
