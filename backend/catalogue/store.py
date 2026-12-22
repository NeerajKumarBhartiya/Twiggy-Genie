"""Transactional v1 catalogue import and parameterized menu search."""
import hashlib
import io
import json
import zipfile

SOURCE = "c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f"
ALLERGENS = ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut")
R = "id name city cuisine description lat lng rating open_hours is_open price_band".split()
D = "id restaurant_id name veg_type jain_friendly spice_level price_paise prep_minutes rating".split()


def rows(blob):
    if hashlib.sha256(blob).hexdigest() != SOURCE:
        raise ValueError("Expected the unchanged official Twiggy Genie v1 ZIP")
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        restaurants, dishes = [
            json.loads(archive.read(f"twiggy_genie_v1/{table}.json"))
            for table in ("restaurants", "dishes")
        ]
    links = []
    for dish in dishes:
        price = dish.pop("price")
        if type(price) is not int or price <= 0:
            raise ValueError("Expected positive integer rupees")
        dish["price_paise"] = price * 100
        links.extend((dish["id"], name) for name in dish.pop("allergens"))
    return {
        "restaurants": (R, [tuple(r[k] for k in R) for r in restaurants]),
        "dishes": (D, [tuple(d[k] for k in D) for d in dishes]),
        "allergens": (["name"], [(a,) for a in ALLERGENS]),
        "dish_allergens": (["dish_id", "allergen"], links),
    }


def marker(db):
    return "?" if type(db).__module__ == "sqlite3" else "%s"


def verify(db, data):
    for table, (fields, expected) in data.items():
        actual = db.execute(f"SELECT {','.join(fields)} FROM {table}").fetchall()
        if sorted(actual) != sorted(expected):
            raise ValueError(f"Catalogue drift in {table}. No data overwritten.")
    return {table: len(items) for table, (_, items) in data.items()}


def seed(db, schema, blob):
    """Caller owns the transaction. Refuse conflicting schemas or changed data."""
    data = rows(blob)
    p = marker(db)
    if p == "%s":
        db.execute("SELECT pg_advisory_xact_lock(720311)")
        db.execute("CREATE SCHEMA IF NOT EXISTS catalogue")
        db.execute("SET LOCAL search_path TO catalogue, pg_catalog")
        exists = db.execute("SELECT to_regclass('catalogue.catalogue_versions')").fetchone()[0]
    else:
        # SQLite can execute schema changes before starting an implicit transaction.
        if not db.in_transaction:
            db.execute("BEGIN")
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='catalogue_versions'").fetchone()
    signature = (1, SOURCE, hashlib.sha256(schema.encode()).hexdigest())
    if exists:
        if db.execute("SELECT version,source_sha256,schema_sha256 FROM catalogue_versions").fetchall() != [signature]:
            raise ValueError("Unexpected schema or dataset version")
    else:
        # Migration 001 contains only simple DDL statements.
        for statement in schema.split(";"):
            if statement.strip():
                db.execute(statement)
        cur = db.cursor()
        for table, (fields, items) in data.items():
            params = ",".join([p] * len(fields))
            cur.executemany(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({params})", items)
        cur.execute(f"INSERT INTO catalogue_versions VALUES ({p},{p},{p})", signature)
        cur.close()
    return verify(db, data)


def search(db, city, diet, avoid=(), *, restaurant=None, max_unit_paise=None):
    """Return open menu items. Prices exclude fees and delivery."""
    diets = {"veg": "d.veg_type='veg'", "jain": "d.jain_friendly AND d.veg_type='veg'",
             "eggetarian": "d.veg_type IN ('veg','egg')", "nonveg": "TRUE"}
    if diet not in diets or not isinstance(avoid, (list, tuple, set, frozenset)) or set(avoid) - set(ALLERGENS):
        raise ValueError("Unrecognized dietary restriction")
    p = marker(db)
    prefix = "" if p == "?" else "catalogue."
    where = ["r.is_open", f"r.city={p}", diets[diet]]
    values = [city]
    if restaurant is not None:
        where.append(f"r.id={p}")
        values.append(restaurant)
    if max_unit_paise is not None:
        if type(max_unit_paise) is not int or max_unit_paise < 0:
            raise ValueError("Invalid unit price limit")
        where.append(f"d.price_paise<={p}")
        values.append(max_unit_paise)
    if avoid:
        params = ",".join([p] * len(avoid))
        where.append(f"NOT EXISTS (SELECT 1 FROM {prefix}dish_allergens a "
                     f"WHERE a.dish_id=d.id AND a.allergen IN ({params}))")
        values.extend(avoid)
    return db.execute(
        f"SELECT d.id,d.name,d.price_paise,r.id,r.name FROM {prefix}dishes d "
        f"JOIN {prefix}restaurants r ON r.id=d.restaurant_id WHERE "
        + " AND ".join(where) + " ORDER BY d.rating DESC,d.id", tuple(values)
    ).fetchall()


def migrate(dsn, schema, blob):
    import psycopg
    with psycopg.connect(dsn, connect_timeout=8) as db:
        return seed(db, schema, blob)
