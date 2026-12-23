"""Password hashing and opaque bearer credentials."""

import hashlib
import re
import secrets
from threading import BoundedSemaphore

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=1,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)
_slots = BoundedSemaphore(2)
_dummy = _hasher.hash(secrets.token_urlsafe(32))


class AuthBusy(Exception):
    pass


def hash_password(password):
    if not _slots.acquire(timeout=2):
        raise AuthBusy()
    try:
        return _hasher.hash(password)
    finally:
        _slots.release()


def password_valid(password, stored):
    if not _slots.acquire(timeout=2):
        raise AuthBusy()
    try:
        try:
            valid = _hasher.verify(stored or _dummy, password)
        except (VerificationError, InvalidHashError):
            valid = False
        return bool(stored and valid)
    finally:
        _slots.release()


def new_token():
    return secrets.token_urlsafe(32)


def digest_token(token):
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return None
    return hashlib.sha256(token.encode("ascii")).digest()
