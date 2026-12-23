"""Commerce entry point for identity, search, cart and checkout routes."""

from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import Field

from backend.commerce.cart import CartEdit, CartViolation
from backend.commerce.cart_store import CartState, InvalidSession, cart_state
from backend.commerce.commerce_api import bearer, create_app
from backend.commerce.identity_api import unauthorized
from backend.commerce.order_store import (
    AdditionalConfirmation,
    PlacedOrder,
    Placement,
    place_order,
)
from backend.commerce.preview import CheckoutLimits
from backend.commerce.preview_store import OrderPreview, issue_preview
from backend.commerce.tracking_store import OrderState, order_state

app = create_app()


class CartChange(CartEdit):
    expected_revision: int = Field(ge=0, le=9223372036854775807)


def commerce_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str:
    if credentials is None:
        raise unauthorized()
    return credentials.credentials


@contextmanager
def checkout_errors():
    try:
        yield
    except InvalidSession:
        raise unauthorized() from None
    except CartViolation as exc:
        reason = str(exc)
        status = (
            404
            if reason in {"unknown_dish", "item_not_in_cart", "order_not_found"}
            else 409
        )
        raise HTTPException(status_code=status, detail=reason) from None


def dispatch(token: str, change: CartChange | None = None) -> CartState:
    with checkout_errors():
        return cart_state(
            token,
            change,
            expected_revision=change.expected_revision if change else None,
        )


@app.get("/api/cart")
def view_cart(token: Annotated[str, Depends(commerce_token)]) -> CartState:
    """Read current quantities and merchandise totals before checkout fees."""
    return dispatch(token)


@app.patch("/api/cart")
def edit_cart(
    change: CartChange, token: Annotated[str, Depends(commerce_token)]
) -> CartState:
    """Apply one edit to the revision returned by GET /api/cart."""
    return dispatch(token, change)


@app.post("/api/orders/preview")
def preview_order(
    limits: CheckoutLimits, token: Annotated[str, Depends(commerce_token)]
) -> OrderPreview:
    """Quote the current cart and replace any earlier confirmation."""
    with checkout_errors():
        return issue_preview(token, limits)


@app.post("/api/orders/place")
def submit_order(
    request: Placement, token: Annotated[str, Depends(commerce_token)]
) -> PlacedOrder | AdditionalConfirmation:
    """Only PLACED means an order exists. Ask again before submitting a second ID."""
    with checkout_errors():
        return place_order(token, request)


@app.get("/api/orders/{order_id}")
def track_order(
    order_id: UUID, token: Annotated[str, Depends(commerce_token)]
) -> OrderState:
    """Return the current delivery stage of an owned order."""
    with checkout_errors():
        return order_state(token, order_id)


@app.post("/api/orders/{order_id}/cancel")
def cancel_order(
    order_id: UUID, token: Annotated[str, Depends(commerce_token)]
) -> OrderState:
    """Cancel an owned order before preparation begins."""
    with checkout_errors():
        return order_state(token, order_id, cancel=True)
