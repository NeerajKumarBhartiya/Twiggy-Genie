"""Read-only catalogue HTTP routes. All prices are integer paise."""
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from .store import ALLERGENS, SOURCE, marker, search

app = FastAPI(docs_url="/swagger", swagger_ui_parameters={"displayRequestDuration": True},
              title="Twiggy Genie Catalogue", version="0.1.0",
              description="Local development catalogue. Dish prices exclude delivery and fees.")


@app.get("/docs", include_in_schema=False)
def explorer():
    return FileResponse(Path(__file__).with_name("explorer.html"), media_type="text/html",
                        headers={"Cache-Control": "no-store"})


class Health(BaseModel):
    status: Literal["ready"]
    catalogue_version: int


class Restaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


class Dish(BaseModel):
    id: str
    name: str
    price_paise: int = Field(description="Unit price in paise before delivery and fees")
    restaurant_id: str
    restaurant_name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    prep_minutes: int
    rating: float
    allergens: list[str]


class Results(BaseModel):
    total: int
    limit: int
    offset: int


class RestaurantPage(Results):
    items: list[Restaurant]


class DishPage(Results):
    items: list[Dish]


class Menu(DishPage):
    restaurant_id: str
    is_open: bool


def connection():
    import psycopg
    try:
        password = Path("/run/secrets/reader").read_text().strip()
        with psycopg.connect(host="db", dbname="twiggy", user="catalogue_reader",
                             password=password, connect_timeout=4,
                             options="-c default_transaction_read_only=on -c statement_timeout=4000") as db:
            yield db
    except (psycopg.Error, OSError):
        raise HTTPException(503, "Catalogue temporarily unavailable") from None


def table(db, name):
    return name if marker(db) == "?" else "catalogue." + name


class Page(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0, le=100000)


class RestaurantQuery(Page):
    city: str = Field(min_length=1, max_length=64, examples=["Bengaluru"])
    cuisine: str | None = Field(None, min_length=1, max_length=64)
    open_only: bool = True


class Filters(Page):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] = "nonveg"
    avoid: list[str] = Field(default_factory=list, max_length=7, description="Repeat for each excluded allergen",
                             examples=[["gluten", "tree_nut"]])
    max_unit_paise: int | None = Field(None, ge=0, le=2_147_483_647)
    min_spice: int = Field(0, ge=0, le=5)
    max_spice: int = Field(5, ge=0, le=5)
    q: str | None = Field(None, min_length=1, max_length=100)


class DishQuery(Filters):
    city: str = Field(min_length=1, max_length=64, examples=["Bengaluru"])


def page(items, options):
    return dict(total=len(items), limit=options.limit, offset=options.offset,
                items=items[options.offset:options.offset + options.limit])


@app.get("/health", tags=["System"], response_model=Health,
         summary="Check catalogue health")
def health(db=Depends(connection)):
    version = table(db, "catalogue_versions")
    if db.execute(f"SELECT source_sha256 FROM {version} WHERE version=1").fetchone() != (SOURCE,):
        raise HTTPException(503, "Catalogue missing or outdated")
    return {"status": "ready", "catalogue_version": 1}


@app.get("/restaurants", tags=["Restaurants"], response_model=RestaurantPage,
         summary="List restaurants")
def restaurants(options: Annotated[RestaurantQuery, Query()], db=Depends(connection)):
    p = marker(db)
    columns = "id,name,city,cuisine,rating,open_hours,is_open,price_band"
    statement = f"SELECT {columns} FROM {table(db,'restaurants')} WHERE lower(city)=lower({p})"
    params = [options.city]
    if options.open_only:
        statement += " AND is_open"
    if options.cuisine:
        statement += f" AND lower(cuisine)=lower({p})"
        params.append(options.cuisine)
    entries = db.execute(statement + " ORDER BY rating DESC,id", tuple(params))
    items = [dict(zip(columns.split(","), row)) for row in entries]
    for item in items:
        item["is_open"] = bool(item["is_open"])
    return page(items, options)


def filtered(db, city, options, restaurant=None):
    if set(options.avoid) - set(ALLERGENS):
        raise HTTPException(422, "Unknown allergen. Allowed values are " + ", ".join(ALLERGENS))
    if options.min_spice > options.max_spice:
        raise HTTPException(422, "min_spice must be at most max_spice")
    matches = search(db, city, options.diet, options.avoid, restaurant=restaurant,
                     max_unit_paise=options.max_unit_paise)
    # One query for details and allergen labels for the selected city.
    if not matches:
        return page([], options)
    ids = tuple(row[0] for row in matches)
    placeholders = ",".join([marker(db)] * len(ids))
    details = {}
    for key, veg, jain, spice, prep, rating, allergen in db.execute(
        f"SELECT d.id,d.veg_type,d.jain_friendly,d.spice_level,d.prep_minutes,d.rating,a.allergen "
        f"FROM {table(db,'dishes')} d LEFT JOIN {table(db,'dish_allergens')} a ON d.id=a.dish_id "
        f"WHERE d.id IN ({placeholders}) ORDER BY d.id,a.allergen", ids
    ):
        item = details.setdefault(key, dict(veg_type=veg, jain_friendly=bool(jain), spice_level=spice,
                                            prep_minutes=prep, rating=rating, allergens=[]))
        if allergen:
            item["allergens"].append(allergen)
    result = []
    for key, name, price, rid, restaurant_name in matches:
        info = details[key]
        if not options.min_spice <= info["spice_level"] <= options.max_spice:
            continue
        if options.q and options.q.casefold() not in name.casefold():
            continue
        result.append(dict(id=key, name=name, price_paise=price, restaurant_id=rid,
                           restaurant_name=restaurant_name, **info))
    return page(result, options)


@app.get("/dishes", tags=["Dishes"], response_model=DishPage,
         summary="Search dishes")
def dishes(options: Annotated[DishQuery, Query()], db=Depends(connection)):
    p = marker(db)
    city = db.execute(f"SELECT city FROM {table(db,'restaurants')} WHERE lower(city)=lower({p}) LIMIT 1",
                      (options.city,)).fetchone()
    return filtered(db, city[0] if city else options.city, options)


@app.get("/restaurants/{restaurant_id}/menu", tags=["Restaurants"], response_model=Menu,
         summary="Get restaurant menu")
def menu(restaurant_id: str, options: Annotated[Filters, Query()], db=Depends(connection)):
    row = db.execute(f"SELECT city,is_open FROM {table(db,'restaurants')} WHERE id={marker(db)}",
                     (restaurant_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Restaurant not found")
    return dict(restaurant_id=restaurant_id, is_open=bool(row[1]),
                **filtered(db, row[0], options, restaurant_id))
