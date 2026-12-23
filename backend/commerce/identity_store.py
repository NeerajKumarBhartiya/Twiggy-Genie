"""Transactional identity operations. All user-facing reads use authenticated IDs."""

from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from .auth import digest_token, new_token
from .models import UserProfile

# Mean restaurant coordinates, computed from the verified official dataset.
EVAL_LOCATIONS = {
    "Bengaluru": (12.968014, 77.587095),
    "Chennai": (13.068929, 80.274671),
    "Delhi": (28.622484, 77.214566),
    "Hyderabad": (17.389227, 78.48036),
    "Mumbai": (19.058968, 72.878222),
    "Pune": (18.51159, 73.874473),
}


@contextmanager
def db_connection():
    with psycopg.connect(
        host="db",
        dbname="twiggy",
        user="commerce_api",
        password=Path("/run/secrets/commerce").read_text().strip(),
        connect_timeout=4,
        options="-c statement_timeout=4000 -c search_path=pg_catalog",
        row_factory=dict_row,
    ) as conn:
        yield conn


def bind_identity(conn, user_id):
    """Use only a server-generated ID or the owner of a verified session."""
    conn.execute("SELECT set_config('twiggy.user_id', %s, true)", (str(user_id),))


def set_profile(conn, user_id, profile, simulated=False):
    conn.execute(
        """
      INSERT INTO commerce.profiles(user_id,city,address,latitude,longitude,diet,budget_paise,location_is_simulated)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
      ON CONFLICT(user_id) DO UPDATE SET city=excluded.city,address=excluded.address,
        latitude=excluded.latitude,longitude=excluded.longitude,diet=excluded.diet,
        budget_paise=excluded.budget_paise,location_is_simulated=excluded.location_is_simulated,
        updated_at=clock_timestamp()
    """,
        (
            user_id,
            profile.city,
            profile.address,
            profile.latitude,
            profile.longitude,
            profile.diet,
            profile.budget_paise,
            simulated,
        ),
    )
    conn.execute("DELETE FROM commerce.profile_allergens WHERE user_id=%s", (user_id,))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO commerce.profile_allergens(user_id,allergen) VALUES (%s,%s)",
            [(user_id, a) for a in profile.allergens],
        )


def create_user(conn, profile, email=None, password_hash=None, evaluation=False):
    user_id = uuid4()
    bind_identity(conn, user_id)
    conn.execute(
        "INSERT INTO commerce.users(id,email,password_hash,is_evaluation) VALUES (%s,%s,%s,%s)",
        (user_id, email, password_hash, evaluation),
    )
    if evaluation:
        lat, lng = EVAL_LOCATIONS[profile.city]
        profile = UserProfile(
            **profile.model_dump(),
            address="Simulated evaluation location, " + profile.city,
            latitude=lat,
            longitude=lng,
        )
    set_profile(conn, user_id, profile, evaluation)
    return user_id


def login_user(conn, email):
    return conn.execute(
        "SELECT id,password_hash FROM commerce.users WHERE email=%s AND NOT is_evaluation",
        (email,),
    ).fetchone()


def issue_session(conn, user_id, evaluation=False):
    token = new_token()
    conn.execute(
        """INSERT INTO commerce.sessions(token_digest,user_id,expires_at)
                    VALUES (%s,%s,clock_timestamp() + make_interval(secs => %s))""",
        (digest_token(token), user_id, 3600 if evaluation else 28800),
    )
    return token


def session_user(conn, token):
    bind_identity(conn, "")
    digest = digest_token(token)
    if digest is None:
        return None
    user = conn.execute(
        """SELECT u.id,u.is_evaluation FROM commerce.sessions s
      JOIN commerce.users u ON u.id=s.user_id WHERE s.token_digest=%s
      AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp()""",
        (digest,),
    ).fetchone()

    if user:
        bind_identity(conn, user["id"])
    return user


def revoke(conn, token):
    conn.execute(
        "UPDATE commerce.sessions SET revoked_at=clock_timestamp() WHERE token_digest=%s AND revoked_at IS NULL",
        (digest_token(token),),
    )


def get_profile(conn, user_id):
    p = conn.execute(
        """SELECT user_id,city,address,latitude,longitude,diet,budget_paise,location_is_simulated
            ,ARRAY(SELECT a.allergen FROM commerce.profile_allergens a
               WHERE a.user_id=p.user_id ORDER BY a.allergen) AS allergens
      FROM commerce.profiles p WHERE p.user_id=%s""",
        (user_id,),
    ).fetchone()
    p["budget"] = p.pop("budget_paise") // 100
    return p
