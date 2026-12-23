"""Coordinate prompt versions across workers. No dialogue or raw approvals are stored."""

import hashlib
from contextlib import contextmanager
from datetime import datetime
from uuid import UUID

from backend.commerce import identity_store
from backend.commerce.auth import digest_token
from backend.commerce.cart_store import InvalidSession


@contextmanager
def _session(token: str):
    digest = digest_token(token)
    if digest is None:
        raise InvalidSession
    with identity_store.db_connection() as db:
        if not identity_store.session_user(db, token):
            raise InvalidSession
        db.execute("SELECT set_config('twiggy.session_hex',%s,true)", (digest.hex(),))
        yield db, digest


def _digest(prompt_id: str) -> bytes:
    if not prompt_id:
        raise ValueError("Missing prompt ID")
    return hashlib.sha256(prompt_id.encode()).digest()


def begin(token: str, conversation_id: UUID) -> int:
    """Invalidate earlier questions before requesting a new preview."""
    with _session(token) as (db, digest):
        row = db.execute(
            """
            INSERT INTO commerce.genie_prompts AS p (session_digest,conversation_id)
            VALUES (%s,%s)
            ON CONFLICT (session_digest,conversation_id) DO UPDATE
            SET generation=p.generation+1,prompt_digest=NULL,expires_at=NULL
            RETURNING generation
        """,
            (digest, conversation_id),
        ).fetchone()
        return row["generation"]


def publish(
    token: str,
    conversation_id: UUID,
    generation: int,
    prompt_id: str,
    expires_at: datetime,
) -> bool:
    """Reject stale preview results and expired questions."""
    if expires_at.utcoffset() is None:
        raise ValueError("Timezone required")
    with _session(token) as (db, digest):
        row = db.execute(
            """
            UPDATE commerce.genie_prompts SET prompt_digest=%s,expires_at=%s
            WHERE session_digest=%s AND conversation_id=%s AND generation=%s
              AND prompt_digest IS NULL AND %s > clock_timestamp()
            RETURNING generation
        """,
            (
                _digest(prompt_id),
                expires_at,
                digest,
                conversation_id,
                generation,
                expires_at,
            ),
        ).fetchone()
        return row is not None


def consume(token: str, conversation_id: UUID, generation: int, prompt_id: str) -> bool:
    """Consume a matching reply once before dispatch. This alone never approves checkout."""
    with _session(token) as (db, digest):
        row = db.execute(
            """
            UPDATE commerce.genie_prompts
            SET generation=generation+1,prompt_digest=NULL,expires_at=NULL
            WHERE session_digest=%s AND conversation_id=%s AND generation=%s
              AND prompt_digest=%s AND expires_at>clock_timestamp()
            RETURNING generation
        """,
            (digest, conversation_id, generation, _digest(prompt_id)),
        ).fetchone()
        return row is not None
