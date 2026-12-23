"""Identity HTTP contract; mounted independently until commerce integration."""

from hashlib import sha256
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr

from . import auth
from . import identity_store as store
from .models import EvalProfile, UserProfile


class Signup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    password: SecretStr = Field(min_length=15, max_length=128)
    profile: UserProfile


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    password: SecretStr = Field(min_length=1, max_length=128)


class TokenResult(BaseModel):
    token: str


class ProfileResult(UserProfile):
    user_id: UUID
    location_is_simulated: bool


class RateLimit:
    """Shared fixed-minute counters. All workers must use the same database."""

    def __init__(self, connection):
        self.connection = connection

    @staticmethod
    def minute(conn):
        return conn.execute(
            "SELECT floor(extract(epoch FROM clock_timestamp()) / 60)::bigint AS minute"
        ).fetchone()["minute"]

    @staticmethod
    def reserve(conn, scope, key, minute, limit):
        row = conn.execute(
            """
            INSERT INTO commerce.auth_limits AS existing (scope, client_key, minute_id, hits)
            VALUES (%s, %s, %s, 1)
            ON CONFLICT (scope, client_key) DO UPDATE SET
                minute_id = EXCLUDED.minute_id,
                hits = CASE WHEN existing.minute_id < EXCLUDED.minute_id
                            THEN 1 ELSE existing.hits + 1 END
            WHERE existing.minute_id < EXCLUDED.minute_id
               OR (existing.minute_id = EXCLUDED.minute_id AND existing.hits < %s)
            RETURNING hits
        """,
            (scope, key, minute, limit),
        ).fetchone()
        if row is None:
            raise HTTPException(429, "Too many requests", headers={"Retry-After": "60"})

    def check(self, request, bucket, limit):
        host = request.client.host if request.client else "unknown"
        key = sha256(host.encode("utf-8")).digest()
        # Roll back both counters on rejection. Commit before checking credentials
        # so failed login attempts still consume the allowance.
        with self.connection() as conn:
            minute = self.minute(conn)
            self.reserve(conn, "global", bytes(32), minute, 240)
            self.reserve(conn, bucket, key, minute, limit)


def unauthorized():
    return HTTPException(
        401, "Invalid or expired credentials", headers={"WWW-Authenticate": "Bearer"}
    )


def create_app(connection=store.db_connection):
    app = FastAPI(title="Twiggy Genie Identity", version="0.1.0")
    bearer = HTTPBearer(auto_error=False)
    limiter = RateLimit(connection)

    @app.middleware("http")
    async def prevent_cache(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_body(request, exc):
        return JSONResponse(
            status_code=422, content={"detail": "Invalid request fields"}
        )

    @app.exception_handler(auth.AuthBusy)
    @app.exception_handler(psycopg.Error)
    async def unavailable(request, exc):
        return JSONResponse(
            status_code=503, content={"detail": "Service temporarily unavailable"}
        )

    def credentials(
        value: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ):
        if value is None or auth.digest_token(value.credentials) is None:
            raise unauthorized()
        return value.credentials

    def resolve(conn, token):
        user = store.session_user(conn, token)
        if not user:
            raise unauthorized()
        return user

    @app.post("/api/auth/signup", response_model=TokenResult, status_code=201)
    def signup(body: Signup, request: Request):
        limiter.check(request, "password", 15)
        hashed = auth.hash_password(body.password.get_secret_value())
        try:
            with connection() as conn:
                uid = store.create_user(conn, body.profile, body.email.lower(), hashed)
                token = store.issue_session(conn, uid)
        except psycopg.errors.UniqueViolation:
            raise HTTPException(409, "Account already exists") from None
        return TokenResult(token=token)

    @app.post("/api/auth/login", response_model=TokenResult)
    def login(body: Login, request: Request):
        limiter.check(request, "password", 15)
        with connection() as conn:
            user = store.login_user(conn, body.email.lower())
            if not auth.password_valid(
                body.password.get_secret_value(),
                user["password_hash"] if user else None,
            ):
                raise unauthorized()
            token = store.issue_session(conn, user["id"])
        return TokenResult(token=token)

    @app.post("/api/eval/token", response_model=TokenResult)
    def eval_token(body: EvalProfile, request: Request):
        limiter.check(request, "evaluation", 90)
        with connection() as conn:
            uid = store.create_user(conn, body, evaluation=True)
            token = store.issue_session(conn, uid, evaluation=True)
        return TokenResult(token=token)

    @app.get("/api/profile", response_model=ProfileResult)
    def profile(token: Annotated[str, Depends(credentials)]):
        with connection() as conn:
            user = resolve(conn, token)
            return store.get_profile(conn, user["id"])

    @app.put("/api/profile", response_model=ProfileResult)
    def update_profile(body: UserProfile, token: Annotated[str, Depends(credentials)]):
        with connection() as conn:
            user = resolve(conn, token)
            if user["is_evaluation"]:
                raise HTTPException(403, "Evaluation profile is fixed")
            store.set_profile(conn, user["id"], body)
            return store.get_profile(conn, user["id"])

    @app.post("/api/auth/logout", status_code=204, response_class=Response)
    def logout(token: Annotated[str, Depends(credentials)]):
        with connection() as conn:
            resolve(conn, token)
            store.revoke(conn, token)
        return Response(status_code=204)

    return app


app = create_app()
