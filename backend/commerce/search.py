"""Profile-aware dish search. Price caps apply to one dish before fees."""

from math import asin, ceil, cos, radians, sin, sqrt

from pydantic import BaseModel, ConfigDict, Field

from backend.catalogue.store import marker
from backend.commerce.models import Allergen, Diet, Latitude, Longitude, UserProfile


class SearchFilters(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True
    )
    cuisine: str | None = Field(default=None, min_length=1, max_length=80)
    dish: str | None = Field(default=None, min_length=1, max_length=150)
    diet: Diet | None = None
    avoid: list[Allergen] = Field(default_factory=list, max_length=7)
    min_rating: float = Field(default=0, ge=0, le=5)
    max_unit_paise: int | None = Field(default=None, ge=0)
    max_eta_minutes: int | None = Field(default=None, ge=0)
    min_spice: int = Field(default=0, ge=0, le=5)


class Coordinates(BaseModel):
    latitude: Latitude
    longitude: Longitude


def distance_km(origin: Coordinates, destination: Coordinates) -> float:
    """Great-circle distance on a spherical Earth."""
    a, b = radians(origin.latitude), radians(destination.latitude)
    delta = radians(destination.longitude - origin.longitude)
    h = sin((b - a) / 2) ** 2 + cos(a) * cos(b) * sin(delta / 2) ** 2
    return 12742.0 * asin(sqrt(max(0.0, min(1.0, h))))


def permits(diet: Diet, kind: str, jain: bool) -> bool:
    if kind not in ("veg", "egg", "nonveg"):
        return False
    if diet == "jain":
        return kind == "veg" and jain
    if diet == "veg":
        return kind == "veg"
    if diet == "eggetarian":
        return kind in ("veg", "egg")
    return diet == "nonveg"


def search_dishes(db, profile: UserProfile, filters: SearchFilters) -> list[dict]:
    """Pass the authenticated profile and a catalogue connection using tuple rows."""
    param = marker(db)
    prefix = "" if param == "?" else "catalogue."
    rows = db.execute(
        f"""SELECT r.id, r.name, r.cuisine, r.rating, r.lat, r.lng,
                   d.id, d.name, d.price_paise, d.prep_minutes, d.rating,
                   d.spice_level, d.veg_type, d.jain_friendly, a.allergen
            FROM {prefix}restaurants r
            JOIN {prefix}dishes d ON d.restaurant_id=r.id
            LEFT JOIN {prefix}dish_allergens a ON a.dish_id=d.id
            WHERE r.is_open AND r.city={param} AND r.rating>={param}
              AND d.spice_level>={param}
            ORDER BY d.id, a.allergen""",
        (profile.city, filters.min_rating, filters.min_spice),
    )
    grouped = {}
    for row in rows:
        fields, allergens = grouped.setdefault(row[6], (row[:14], []))
        if row[14] is not None:
            allergens.append(row[14])

    blocked = set(profile.allergens).union(filters.avoid)
    origin = Coordinates(latitude=profile.latitude, longitude=profile.longitude)
    results = []
    for fields, allergens in grouped.values():
        (
            rid,
            restaurant,
            cuisine,
            stars,
            lat,
            lng,
            did,
            name,
            price,
            prep,
            rating,
            spice,
            kind,
            jain,
        ) = fields
        if blocked.intersection(allergens) or not permits(profile.diet, kind, jain):
            continue
        if filters.diet and not permits(filters.diet, kind, jain):
            continue
        if filters.cuisine and cuisine.casefold() != filters.cuisine.strip().casefold():
            continue
        if filters.dish and filters.dish.strip().casefold() not in name.casefold():
            continue
        if filters.max_unit_paise is not None and price > filters.max_unit_paise:
            continue
        km = distance_km(origin, Coordinates(latitude=lat, longitude=lng))
        # Simulated travel at 20 km/h, rounded up to whole minutes.
        travel = ceil(km * 3)
        eta = prep + travel
        if filters.max_eta_minutes is not None and eta > filters.max_eta_minutes:
            continue
        results.append(
            {
                "restaurant_id": rid,
                "restaurant_name": restaurant,
                "cuisine": cuisine,
                "restaurant_rating": stars,
                "id": did,
                "name": name,
                "price_paise": price,
                "prep_minutes": prep,
                "rating": rating,
                "spice_level": spice,
                "veg_type": kind,
                "jain_friendly": bool(jain),
                "allergens": allergens,
                "distance_km": round(km, 3),
                "travel_minutes": travel,
                "eta_minutes": eta,
            }
        )
    return sorted(results, key=lambda d: (d["eta_minutes"], -d["rating"], d["id"]))
