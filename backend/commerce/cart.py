"""Cart rules shared by commerce endpoints and order previews."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.commerce.models import Allergen, UserProfile
from backend.commerce.search import permits

MAX_QUANTITY = 99
EXTRA_CONFIRMATION_PAISE = 200_000


class CartEdit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    action: Literal["add", "set", "remove", "clear", "swap"]
    dish_id: str | None = Field(default=None, pattern=r"^D[0-9]{4}$")
    quantity: int | None = Field(default=None, ge=1, le=MAX_QUANTITY)

    replacement_id: str | None = Field(default=None, pattern=r"^D[0-9]{4}$")

    @model_validator(mode="after")
    def check_action(self):
        if (self.action == "clear") != (self.dish_id is None):
            raise ValueError("Only clear omits the dish ID")
        if (self.action in ("add", "set")) != (self.quantity is not None):
            raise ValueError("Only add and set require a quantity")
        if (self.action == "swap") != (self.replacement_id is not None):
            raise ValueError("Only swap requires a replacement ID")
        if self.action == "swap" and self.replacement_id == self.dish_id:
            raise ValueError("Choose a different dish")
        return self


class CatalogueItem(BaseModel):
    """Construct from server-side catalogue rows only."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    dish_id: str
    city: str
    is_open: bool
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    allergens: list[Allergen]
    price_paise: int = Field(gt=0)


class CartViolation(ValueError):
    """Stable reason for rejecting a proposed cart."""


def apply_edit(current: dict[str, int], edit: CartEdit) -> dict[str, int]:
    """Build a candidate without modifying the saved quantities."""
    result = current.copy()
    key = edit.dish_id
    if key is None:
        return {}
    if edit.action != "add" and key not in current:
        raise CartViolation("item_not_in_cart")
    if edit.action == "swap":
        replacement = edit.replacement_id
        if replacement is None:
            raise CartViolation("invalid_edit")
        if replacement in current:
            raise CartViolation("replacement_already_in_cart")
        result[replacement] = result.pop(key)
        return result
    if edit.action == "remove":
        del result[key]
    else:
        quantity = edit.quantity
        if quantity is None:
            raise CartViolation("invalid_quantity")
        if edit.action == "add":
            quantity += current.get(key, 0)
        if quantity > MAX_QUANTITY:
            raise CartViolation("quantity_limit")
        result[key] = quantity
    return result


class CartTotals(BaseModel):
    subtotal_paise: int
    fees_paise: int
    total_paise: int
    over_budget: bool
    requires_extra_confirmation: bool


def quote_cart(
    quantities: dict[str, int],
    catalogue: dict[str, CatalogueItem],
    profile: UserProfile,
    *,
    fees_paise: int,
) -> CartTotals:
    """Check every line against current data. Fees come from the service."""
    if type(fees_paise) is not int or fees_paise < 0 or (not quantities and fees_paise):
        raise CartViolation("invalid_fees")
    subtotal = 0
    for key, quantity in quantities.items():
        if type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY:
            raise CartViolation("invalid_quantity")
        item = catalogue.get(key)
        if item is None or item.dish_id != key:
            raise CartViolation("unknown_dish")
        if item.city != profile.city:
            raise CartViolation("wrong_city")
        if not item.is_open:
            raise CartViolation("restaurant_closed")
        if set(profile.allergens).intersection(item.allergens):
            raise CartViolation("allergen_conflict")
        if not permits(profile.diet, item.veg_type, item.jain_friendly):
            raise CartViolation("diet_conflict")
        subtotal += quantity * item.price_paise
    total = subtotal + fees_paise
    return CartTotals(
        subtotal_paise=subtotal,
        fees_paise=fees_paise,
        total_paise=total,
        over_budget=total > profile.budget_paise,
        requires_extra_confirmation=total > EXTRA_CONFIRMATION_PAISE,
    )
