"""Start the persistent local catalogue. Use --stop to stop without erasing data."""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

os.environ["COMPOSE_DISABLE_ENV_FILE"] = "1"
ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ["docker", "compose", "-p", "twiggy-catalogue", "-f", "compose.catalogue.yaml"]
URL = "http://127.0.0.1:8000"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def run(*args, capture=False):
    result = subprocess.run(args, cwd=ROOT, check=True, text=True,
                            stdout=subprocess.PIPE if capture else None)
    if capture:
        return result.stdout.strip()


def credentials():
    folder = ROOT / "local/catalogue-secrets"
    if folder.resolve() != folder:
        raise SystemExit("Unexpected secret directory link")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        folder.chmod(0o700)
    new = not any((folder / name).exists() for name in ("admin","reader"))
    if new and run("docker", "volume", "ls", "-q", "--filter",
                   "name=twiggy-catalogue_pgdata", capture=True):
        raise SystemExit("Existing database found. Restore its original secrets before starting.")
    for key in ("admin", "reader"):
        path = folder / key
        if path.is_symlink():
            raise SystemExit("Unexpected credential link")
        if (ROOT / ".git").exists():
            run("git", "check-ignore", "-q", "--", path.relative_to(ROOT).as_posix())
        if new:
            with path.open("x", encoding="ascii") as out:
                out.write(secrets.token_hex(32))
        if not path.is_file() or len(path.read_bytes()) != 64:
            raise SystemExit("Missing or invalid local database credential")
        # Bind-mounted files must be readable by two distinct non-root container users.
        if os.name != "nt":
            path.chmod(0o444)


def get(path, status=200):
    try:
        with HTTP.open(URL + path, timeout=6) as response:
            if response.status != status:
                raise RuntimeError(f"Unexpected HTTP status for {path}")
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code != status:
            raise
        return None


def verify():
    for _ in range(45):
        try:
            if get("/health").get("status") == "ready":
                break
        except (OSError, ValueError):
            pass
        time.sleep(1)
    else:
        raise SystemExit("API unavailable. Inspect docker compose -f compose.catalogue.yaml logs api")
    listings = get("/restaurants?city=Bengaluru&open_only=false")
    menu = get("/restaurants/R001/menu")
    result = get("/dishes?city=Bengaluru&diet=jain&avoid=gluten&avoid=tree_nut&max_unit_paise=35000&limit=100")
    if listings["total"] != 20 or menu["total"] != 25 or len(result["items"]) != 99:
        raise RuntimeError("Live catalogue counts differ from the reference")
    for dish in result["items"]:
        if (not dish["jain_friendly"] or dish["veg_type"] != "veg" or dish["price_paise"] > 35000
                or set(dish["allergens"]) & {"gluten", "tree_nut"}):
            raise RuntimeError("Invalid filtered live result")
    get("/dishes?city=Delhi&avoid=unknown", 422)
    get("/restaurants/R999/menu", 404)
    print("PASS: HTTP health, 20 listings, 25 menu items, 99 filtered dishes, 422 and 404")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--verify-restart", action="store_true")
    args = parser.parse_args()
    if os.getenv("DOCKER_HOST") or os.getenv("COMPOSE_FILE"):
        raise SystemExit("Use the local Docker context and the project Compose file.")
    if os.name == "nt" and run("docker", "context", "show", capture=True) != "desktop-linux":
        raise SystemExit("Select Docker Desktop Linux containers.")
    if args.stop:
        run(*COMPOSE, "stop")
        return
    if run("docker", "info", "--format", "{{.OSType}}", capture=True) != "linux":
        raise SystemExit("Linux containers required")
    if not run("docker","ps","-q","--filter","label=com.docker.compose.project=twiggy-catalogue",
               "--filter","label=com.docker.compose.service=api",capture=True):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", 8000))
            except OSError:
                raise SystemExit("Port 8000 is occupied. No services were started.") from None
    run(sys.executable, "-B", "scripts/validate_dataset.py")
    run(sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests")
    credentials()
    run(*COMPOSE, "--profile", "check", "config", "--quiet")
    run(*COMPOSE, "--profile", "check", "build", "tests", "db", "seed", "api")
    run(*COMPOSE, "--profile", "check", "run", "--rm", "--no-deps", "tests")
    run(*COMPOSE, "up", "-d", "--wait", "--wait-timeout", "120", "db")
    run(*COMPOSE, "run", "--rm", "--no-deps", "seed")
    run(*COMPOSE, "up", "-d", "--no-deps", "--force-recreate", "api")
    verify()
    if args.verify_restart:
        old = run(*COMPOSE, "ps", "-q", "db", capture=True)
        run(*COMPOSE, "up", "-d", "--force-recreate", "--wait", "--wait-timeout", "120", "db")
        if not old or old == run(*COMPOSE, "ps", "-q", "db", capture=True):
            raise RuntimeError("Database replacement was not confirmed")
        verify()
        print("PASS: catalogue survived database container replacement without reseeding")
    print("Local API is running at " + URL + "/docs")


if __name__ == "__main__":
    main()
