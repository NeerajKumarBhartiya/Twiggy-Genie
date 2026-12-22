"""Run from a checkout with Python 3.11, Docker (Linux AMD64) and the official ZIP.

    python scripts/check_catalogue.py

Both test images are built locally. Docker can reuse its build cache.
The database is temporary. This command never touches a configured application DB.
"""
import base64
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
POSTGRES_FILE = ROOT / "backend/catalogue/Postgres.Dockerfile"
COMMON = [
    "--platform", "linux/amd64", "--pull", "never", "--read-only",
    "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
    "--memory", "768m", "--pids-limit", "128",
    "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=32m,mode=1777",
]


def docker(*args, data=None, env=None, timeout=180):
    result = subprocess.run(
        ["docker", *args], cwd=ROOT, input=data, stdout=subprocess.PIPE,
        env=env, check=True, timeout=timeout,
    )
    return result.stdout.decode().strip()


def build(label, user, *args, data=None):
    print(f"Building {label} (cached layers permitted)...", flush=True)
    output = docker("build", "--quiet", "--load", "--platform", "linux/amd64",
                    *args, data=data, timeout=1200)
    ref = output.splitlines()[-1]
    if not ref.startswith("sha256:"):
        raise RuntimeError(f"Missing image ID for {label}")
    info = docker("image", "inspect", ref, "--format",
                  "{{.Id}} {{.Os}} {{.Architecture}} {{.Config.User}}")
    image, platform, arch, identity = info.split()
    if (platform, arch, identity) != ("linux", "amd64", user):
        raise RuntimeError(f"Unexpected {label} configuration: {info}")
    print(label, image, flush=True)
    return image


CLIENT = r"""
import base64
import psycopg

blob = base64.b64decode(encoded, validate=True)
expected = dict(restaurants=120, dishes=3000, allergens=7, dish_allergens=3133)
with psycopg.connect(host="127.0.0.1", dbname="twiggy_check", user="catalogue_loader",
                     password=secret, connect_timeout=5) as db:
    with db.transaction():
        flags = db.execute(
            "SELECT gss_authenticated, encrypted, credentials_delegated "
            "FROM pg_catalog.pg_stat_gssapi WHERE pid = pg_backend_pid()"
        ).fetchone()
        if flags != (False, False, False):
            raise RuntimeError("Unexpected GSS settings on the local verification connection")
        print("PASS: local PostgreSQL session GSS settings")
    for iteration in (1, 2):
        with db.transaction():
            counts = seed(db, schema, blob)
            if counts != expected:
                raise ValueError(counts)
        print("PASS: PostgreSQL import", iteration, counts)
    with db.transaction(force_rollback=True):
        db.execute("UPDATE catalogue.dishes SET price_paise=1 WHERE id='D0001'")
    with db.transaction():
        price = db.execute("SELECT price_paise FROM catalogue.dishes WHERE id='D0001'").fetchone()
        if price != (34300,):
            raise ValueError("Rollback failed")
        hindi = '\u092a\u0928\u0940\u0930'
        if db.execute("SELECT %s::text", (hindi,)).fetchone() != (hindi,):
            raise ValueError("UTF-8 round trip failed")
        print("PASS: rollback and Hindi round trip")
        sample = search(db, "Bengaluru", "jain", ["gluten", "tree_nut"], max_unit_paise=35000)
        # Independent reference from the original JSON, including exact order.
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            stores = json.loads(archive.read("twiggy_genie_v1/restaurants.json"))
            restaurants = {r["id"]: r["name"] for r in stores
                           if r["city"] == "Bengaluru" and r["is_open"]}
            dishes = json.loads(archive.read("twiggy_genie_v1/dishes.json"))
        reference = [
            (d["id"], d["name"], d["price"] * 100, d["restaurant_id"], restaurants[d["restaurant_id"]])
            for d in sorted(dishes, key=lambda d: (-d["rating"], d["id"]))
            if d["restaurant_id"] in restaurants and d["veg_type"] == "veg"
            and d["jain_friendly"] and d["price"] <= 350
            and not {"gluten", "tree_nut"}.intersection(d["allergens"])
        ]
        if not reference or sample != reference:
            raise ValueError("Filtered menu differs from source data")
        print("PASS: exact filtered menu, including order and prices:", len(sample))
"""


def check_database(pg_image, app_image, blob):
    source = (ROOT / "backend/catalogue/store.py").read_text(encoding="utf8")
    schema = (ROOT / "backend/catalogue/001_catalogue.sql").read_text(encoding="utf8")
    secret = secrets.token_hex(32)
    db = docker(
        "run", "-d", *COMMON, "--network", "none",
        "--tmpfs", "/var/lib/postgresql/data:rw,nosuid,nodev,noexec,size=384m,uid=70,gid=70,mode=0700",
        "--tmpfs", "/var/run/postgresql:rw,nosuid,nodev,noexec,size=16m,uid=70,gid=70,mode=3775",
        "-e", "POSTGRES_PASSWORD", "-e", "POSTGRES_DB=twiggy_check",
        "-e", "PGDATA=/var/lib/postgresql/data/pgdata",
        "-e", ("POSTGRES_INITDB_ARGS=--encoding=UTF8 --locale-provider=icu "
               "--icu-locale=en-IN --auth-host=scram-sha-256 --auth-local=trust"),
        pg_image, "-c", "listen_addresses=127.0.0.1", "-c", "timezone=Asia/Kolkata",
        env=dict(os.environ, POSTGRES_PASSWORD=secrets.token_hex(32)),
    )
    try:
        for _ in range(60):
            if docker("inspect", "--format", "{{.State.Running}}", db) != "true":
                raise RuntimeError("Temporary database exited during startup")
            probe = subprocess.run(
                ["docker", "exec", db, "pg_isready", "-q", "-h", "127.0.0.1",
                 "-U", "postgres", "-d", "twiggy_check"], timeout=10,
            )
            if probe.returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError("PostgreSQL readiness timeout")
        sql = (f"CREATE ROLE catalogue_loader LOGIN PASSWORD '{secret}' NOSUPERUSER NOCREATEDB NOCREATEROLE;"
               "GRANT CREATE ON DATABASE twiggy_check TO catalogue_loader;")
        docker("exec", "-i", db, "psql", "-X", "-v", "ON_ERROR_STOP=1",
               "-U", "postgres", "-d", "twiggy_check", data=sql.encode())
        payload = dict(encoded=base64.b64encode(blob).decode(), schema=schema, secret=secret)
        assignments = "\n".join(f"{k}={v!r}" for k, v in payload.items())
        program = "\n".join([source, assignments, CLIENT])
        print(docker("run", "--rm", "-i", *COMMON, "--network", "container:" + db,
                     app_image, "python", "-I", "-B", "-u", "-", data=program.encode()))
    finally:
        docker("rm", "-f", "-v", db)
        print("Removed disposable PostgreSQL container")


def main():
    blob = (ROOT / "data/twiggy_genie_v1.zip").read_bytes()
    if hashlib.sha256(blob).hexdigest() != "c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f":
        raise ValueError("Expected the unchanged official dataset ZIP")
    subprocess.run([sys.executable, "-B", "scripts/validate_dataset.py"], cwd=ROOT, check=True)
    subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"],
                   cwd=ROOT, check=True)
    if docker("info", "--format", "{{.OSType}}") != "linux":
        raise SystemExit("Select a Linux Docker engine with AMD64 support")
    if not POSTGRES_FILE.is_file():
        raise FileNotFoundError(POSTGRES_FILE)
    app = build("Backend", "10001:10001", "--target", "development", "./backend")
    pg = build("PostgreSQL", "70:70", "--network", "none", "-", data=POSTGRES_FILE.read_bytes())
    check_database(pg, app, blob)
    print("Catalogue verification passed")


if __name__ == "__main__":
    main()
