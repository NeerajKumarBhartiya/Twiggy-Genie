"""Connection settings shared by both restricted application roles."""

import os
import re
from pathlib import Path

_ROLES = {"commerce_api": "commerce", "catalogue_reader": "reader"}


def settings(role: str) -> dict:
    secret = _ROLES[role]
    host = os.environ.get("TWIGGY_DB_HOST")
    if host is None and not any(
        key.startswith("TWIGGY_DB_") or key == "RENDER" for key in os.environ
    ):
        return {
            "host": "db",
            "dbname": "twiggy",
            "user": role,
            "password": Path("/run/secrets", secret).read_text().strip(),
            "connect_timeout": 4,
        }
    password = os.environ.get(f"TWIGGY_DB_{secret.upper()}_PASSWORD", "")
    if (
        not host
        or not re.fullmatch(r"ep-[a-z0-9-]+(?:\.[a-z0-9-]+)+\.neon\.tech", host)
        or "-pooler." in host
        or not password.strip()
    ):
        raise RuntimeError("Expected direct Neon host and application credentials")
    return {
        "host": host,
        "port": 5432,
        "dbname": "twiggy",
        "user": role,
        "password": password,
        "connect_timeout": 12,
        "sslmode": "verify-full",
        "sslrootcert": "/etc/ssl/certs/ca-certificates.crt",
        "channel_binding": "require",
    }
