"""Owner-scoped tracking with a database-enforced cancellation deadline."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from backend.commerce import identity_store as store
from backend.commerce.cart import CartViolation
from backend.commerce.cart_store import InvalidSession
from backend.commerce.lifecycle import STAGES, Status, progress, rank_choices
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


def recent_choices(token: str) -> list[tuple[str, str]]:
    """Rank dishes by distinct delivered orders, breaking ties by recency."""
    with store.db_connection() as db:
        user = store.session_user(db, token)
        if not user or user["is_evaluation"]:
            return []
        rows = db.execute(
            """SELECT quote FROM commerce.orders
               WHERE user_id=%s AND cancelled_at IS NULL
                 AND placed_at <= clock_timestamp() - %s * interval '1 second'
               ORDER BY placed_at DESC, id DESC LIMIT 20""",
            (user["id"], STAGES[-1][0]),
        ).fetchall()
    return rank_choices(CheckoutQuote.model_validate(row["quote"]) for row in rows)


def latest_order_id(token: str) -> str | None:
    """Only resolve an identifier. The MCP tool still checks ownership and status."""
    with store.db_connection() as db:
        user = store.session_user(db, token)
        if not user:
            raise InvalidSession
        row = db.execute(
            """SELECT id FROM commerce.orders WHERE user_id=%s
               ORDER BY placed_at DESC, id DESC LIMIT 1""", (user["id"],)
        ).fetchone()
        return str(row["id"]) if row else None


def order_history(token: str, yesterday: bool = False) -> list[str]:
    """Latest five receipts for this owner. No addresses, tokens or internal identifiers."""
    with store.db_connection() as db:
        user = store.session_user(db, token)
        if not user:
            raise InvalidSession
        rows = db.execute(
            """SELECT placed_at, cancelled_at, quote, statement_timestamp() AS observed,
                      placed_at AT TIME ZONE 'Asia/Kolkata' AS local_time
               FROM commerce.orders WHERE user_id=%s AND
               (NOT %s OR (placed_at AT TIME ZONE 'Asia/Kolkata')::date =
                          (statement_timestamp() AT TIME ZONE 'Asia/Kolkata')::date - 1)
               ORDER BY placed_at DESC, id DESC LIMIT 5""",
            (user["id"], yesterday),
        ).fetchall()
    lines = []
    for row in rows:
        q = CheckoutQuote.model_validate(row["quote"])
        stage = progress(row["placed_at"], row["observed"], cancelled_at=row["cancelled_at"])
        items = [f"{i.quantity} × {i.name}" for d in q.deliveries for i in d.items]
        summary = ", ".join(items[:3])
        if len(items) > 3:
            summary += f" +{len(items)-3} more"
        lines.append(f"{row['local_time']:%d %b %Y %H:%M} IST · {summary} · "
                     f"₹{q.totals.total_paise/100:,.2f} · {stage.status.replace('_', ' ').title()}")
    return lines
