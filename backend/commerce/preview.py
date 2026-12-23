"""Compute a checkout quote from trusted account, cart and catalogue data."""

from math import ceil

from pydantic import BaseModel, ConfigDict, Field

from backend.commerce.cart import CartTotals, CartViolation, CatalogueItem, quote_cart
from backend.commerce.models import Latitude, Longitude, UserProfile
from backend.commerce.search import Coordinates, distance_km


class CheckoutItem(CatalogueItem):
    name: str = Field(min_length=1)
    restaurant_id: str = Field(min_length=1)
    restaurant_name: str = Field(min_length=1)
    lat: Latitude
    lng: Longitude
    prep_minutes: int = Field(gt=0)


class CheckoutLimits(BaseModel):
    """Explicit order limits are separate from the saved budget preference."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    max_total_paise: int | None = Field(default=None, ge=0)
    max_eta_minutes: int | None = Field(default=None, ge=0)


class OrderLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_paise: int
    line_paise: int


class Delivery(BaseModel):
    restaurant_id: str
    restaurant_name: str
    items: list[OrderLine]
    subtotal_paise: int
    prep_minutes: int
    travel_minutes: int
    eta_minutes: int


class CheckoutQuote(BaseModel):
    revision: int = Field(strict=True, ge=0)
    deliveries: list[Delivery]
    totals: CartTotals
    eta_minutes: int
    limits: CheckoutLimits


def build_quote(
    quantities: dict[str, int],
    catalogue: dict[str, CheckoutItem],
    profile: UserProfile,
    *,
    revision: int,
    limits: CheckoutLimits,
    fees_paise: int = 0,
) -> CheckoutQuote:
    """Simulate parallel kitchen preparation and one trip per restaurant."""
    if not quantities:
        raise CartViolation("empty_cart")
    totals = quote_cart(quantities, catalogue, profile, fees_paise=fees_paise)
    if (
        limits.max_total_paise is not None
        and totals.total_paise > limits.max_total_paise
    ):
        raise CartViolation("total_limit_exceeded")
    origin = Coordinates(latitude=profile.latitude, longitude=profile.longitude)
    groups: dict[str, list[CheckoutItem]] = {}
    for key in sorted(quantities):
        item = catalogue[key]
        groups.setdefault(item.restaurant_id, []).append(item)
    deliveries = []
    for rid, items in sorted(groups.items()):
        first = items[0]
        destination = Coordinates(latitude=first.lat, longitude=first.lng)
        travel = ceil(distance_km(origin, destination) * 3)
        prep = max(item.prep_minutes for item in items)
        lines = []
        for item in items:
            if (item.lat, item.lng, item.restaurant_name) != (
                first.lat,
                first.lng,
                first.restaurant_name,
            ):
                raise CartViolation("inconsistent_restaurant")
            count = quantities[item.dish_id]
            lines.append(
                OrderLine(
                    dish_id=item.dish_id,
                    name=item.name,
                    quantity=count,
                    unit_paise=item.price_paise,
                    line_paise=count * item.price_paise,
                )
            )
        deliveries.append(
            Delivery(
                restaurant_id=rid,
                restaurant_name=first.restaurant_name,
                items=lines,
                subtotal_paise=sum(line.line_paise for line in lines),
                prep_minutes=prep,
                travel_minutes=travel,
                eta_minutes=prep + travel,
            )
        )
    eta = max(d.eta_minutes for d in deliveries)
    if limits.max_eta_minutes is not None and eta > limits.max_eta_minutes:
        raise CartViolation("eta_limit_exceeded")
    return CheckoutQuote(
        revision=revision,
        deliveries=deliveries,
        totals=totals,
        eta_minutes=eta,
        limits=limits,
    )
