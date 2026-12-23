"""Authenticated commerce routes."""

from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from backend.catalogue.api import connection
from backend.commerce import identity_api, identity_store
from backend.commerce.models import Allergen, UserProfile
from backend.commerce.search import SearchFilters, search_dishes

bearer = HTTPBearer(auto_error=False)
catalogue_connection = contextmanager(connection)


class SearchRequest(SearchFilters):
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=1000000)


class DishMatch(BaseModel):
    restaurant_id: str
    restaurant_name: str
    cuisine: str
    restaurant_rating: float
    id: str
    name: str
    price_paise: int
    prep_minutes: int
    rating: float
    spice_level: int
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    allergens: list[Allergen]
    distance_km: float
    travel_minutes: int
    eta_minutes: int


class SearchPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[DishMatch]


def current_profile(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> UserProfile:
    if credentials is None:
        raise identity_api.unauthorized()
    with identity_store.db_connection() as db:
        user = identity_store.session_user(db, credentials.credentials)
        if not user:
            raise identity_api.unauthorized()
        row = identity_store.get_profile(db, user["id"])
        return UserProfile.model_validate(
            {key: row[key] for key in UserProfile.model_fields}
        )


def create_app():
    api = identity_api.create_app()
    api.title = "Twiggy Genie Commerce"

    @api.post("/api/commerce/search", response_model=SearchPage)
    def search(
        body: SearchRequest, profile: Annotated[UserProfile, Depends(current_profile)]
    ):
        """Search open restaurants in the saved city. Price caps exclude fees."""
        with catalogue_connection() as db:
            matches = search_dishes(db, profile, body)
        return SearchPage(
            total=len(matches),
            limit=body.limit,
            offset=body.offset,
            items=matches[body.offset : body.offset + body.limit],
        )

    return api


app = create_app()
