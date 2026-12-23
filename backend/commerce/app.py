"""Commerce entry point for identity, search and cart routes."""

from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import Field

from backend.commerce.cart import CartEdit, CartViolation
from backend.commerce.cart_store import CartState, InvalidSession, cart_state
from backend.commerce.commerce_api import bearer, create_app
from backend.commerce.identity_api import unauthorized

app = create_app()


class CartChange(CartEdit):
    expected_revision: int = Field(ge=0, le=9223372036854775807)


def cart_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str:
    if credentials is None:
        raise unauthorized()
    return credentials.credentials


def dispatch(token: str, change: CartChange | None = None) -> CartState:
    try:
        return cart_state(
            token,
            change,
            expected_revision=change.expected_revision if change else None,
        )
    except InvalidSession:
        raise unauthorized() from None
    except CartViolation as exc:
        reason = str(exc)
        status = 404 if reason in {"unknown_dish", "item_not_in_cart"} else 409
        raise HTTPException(status_code=status, detail=reason) from None


@app.get("/api/cart")
def view_cart(token: Annotated[str, Depends(cart_token)]) -> CartState:
    """Read current quantities and merchandise totals before checkout fees."""
    return dispatch(token)


@app.patch("/api/cart")
def edit_cart(
    change: CartChange, token: Annotated[str, Depends(cart_token)]
) -> CartState:
    """Apply one edit to the revision returned by GET /api/cart."""
    return dispatch(token, change)
