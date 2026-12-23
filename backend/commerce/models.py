"""Validated identity/profile contracts. Monetary storage uses integer paise."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

CITIES = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")
ALLERGENS = ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut")
Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
Allergen = Literal["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]
City = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64, strict=True),
]
Address = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500, strict=True),
]
Budget = Annotated[int, Field(strict=True, ge=1, le=1_000_000)]
Latitude = Annotated[float, Field(strict=True, ge=-90, le=90, allow_inf_nan=False)]
Longitude = Annotated[float, Field(strict=True, ge=-180, le=180, allow_inf_nan=False)]


class EvalProfile(BaseModel):
    """Evaluator request fields; budget is integer rupees."""

    model_config = ConfigDict(extra="forbid")
    city: City
    diet: Diet
    allergens: list[Allergen] = Field(max_length=7)
    budget: Budget = 500

    @field_validator("city")
    @classmethod
    def valid_city(cls, value):
        for city in CITIES:
            if city.casefold() == value.casefold():
                return city
        raise ValueError("City not supported")

    @field_validator("allergens")
    @classmethod
    def unique_allergens(cls, value):
        if len(value) != len(set(value)):
            raise ValueError("Duplicate allergen")
        return sorted(value)

    @property
    def budget_paise(self):
        return self.budget * 100


class UserProfile(EvalProfile):
    """Normal profile includes explicit address and map coordinates."""

    address: Address
    latitude: Latitude
    longitude: Longitude

    @field_validator("address")
    @classmethod
    def valid_address(cls, value):
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("Address may not contain control characters")
        return value
