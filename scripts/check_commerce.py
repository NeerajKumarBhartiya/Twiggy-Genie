"""Run commerce integration tests on Docker Desktop for Windows.

Run python -B scripts/check_commerce.py from the repository root with the
official dataset under data/. For rebuilt local images, set TWIGGY_TEST_DEV
and TWIGGY_TEST_DB to their full Docker image IDs (sha256:...).
"""

import os
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

DEV = os.getenv(
    "TWIGGY_TEST_DEV",
    "sha256:2bd70f499e198a2ddab998dcf70c71ae506028b96d6c2bbf4ceaa4cfcf945e2e",
)
DB = os.getenv(
    "TWIGGY_TEST_DB",
    "sha256:b5752af98e107997141f8972b6b85059f1dabb796572ff0bbb93b864b4b68e8c",
)


def run(*args, data=None, timeout=90):
    result = subprocess.run(
        args, input=data, check=False, capture_output=True, timeout=timeout
    )
    if result.returncode:
        raise RuntimeError(
            "Command failed: " + " ".join(args[:3]) + " exit " + str(result.returncode)
        )
    return result.stdout.decode("utf8").strip()


def main(after_mcp=None):
    if not __debug__:
        raise RuntimeError("Run without Python optimization")
    if Path(run("git", "rev-parse", "--show-toplevel")).resolve() != Path.cwd():
        raise RuntimeError("Run from repository root")
    if Path("local").resolve() != Path.cwd() / "local":
        raise RuntimeError("Unexpected local directory")
    Path("local").mkdir(exist_ok=True)
    assert not os.getenv("DOCKER_HOST") and not os.getenv("DOCKER_CONTEXT")
    assert run("docker", "context", "show") == "desktop-linux"
    assert run(
        "docker",
        "context",
        "inspect",
        "desktop-linux",
        "--format",
        "{{.Endpoints.docker.Host}}",
    ).startswith("npipe://")
    assert run("docker", "image", "inspect", "--format", "{{.Id}}", DB) == DB
    assert run("docker", "image", "inspect", "--format", "{{.Id}}", DEV) == DEV
    run("git", "check-ignore", "-q", "--", "local/commerce-test-check/result")
    token = secrets.token_hex(12)
    name = "commerce-test-" + token
    label = "twiggy.commerce-test=" + token
    schema = Path("backend/commerce/001_identity.sql").read_bytes()
    grants = Path("backend/commerce/identity_grants.sql").read_bytes()
    before = run(
        "docker",
        "ps",
        "--no-trunc",
        "-q",
        "--filter",
        "label=com.docker.compose.project=twiggy-catalogue",
    )
    with tempfile.TemporaryDirectory(prefix="commerce-test-", dir="local") as td:
        password = Path(td) / "admin"
        password.write_text(secrets.token_hex(32), encoding="ascii")
        secret = Path(td) / "commerce"
        value = secrets.token_hex(32)
        secret.write_text(value, encoding="ascii")
        assert "," not in str(password.resolve())
        try:
            run("docker", "network", "create", "--internal", "--label", label, name)
            volume = run("docker", "volume", "create", "--label", label, name)
            assert (
                volume == name
                and run(
                    "docker",
                    "volume",
                    "inspect",
                    "--format",
                    '{{index .Labels "twiggy.commerce-test"}}',
                    name,
                )
                == token
            )
            cid = run(
                "docker",
                "run",
                "--pull=never",
                "--platform=linux/amd64",
                "-d",
                "--network=" + name,
                "--network-alias=db",
                "--label",
                label,
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges:true",
                "--tmpfs",
                "/var/run/postgresql:rw,nosuid,nodev,noexec,size=16m,uid=70,gid=70,mode=3775",
                "--tmpfs",
                "/tmp:rw,nosuid,nodev,noexec,size=32m,mode=1777",
                "--mount",
                "type=volume,source=" + volume + ",target=/var/lib/postgresql/data",
                "--mount",
                "type=bind,source="
                + str(password.resolve())
                + ",target=/run/secrets/admin,readonly",
                "-e",
                "POSTGRES_DB=twiggy",
                "-e",
                "PGDATA=/var/lib/postgresql/data/pgdata",
                "-e",
                "POSTGRES_PASSWORD_FILE=/run/secrets/admin",
                "-e",
                "POSTGRES_INITDB_ARGS=--encoding=UTF8 --locale-provider=icu --icu-locale=en-IN --auth-host=scram-sha-256 --auth-local=scram-sha-256",
                DB,
                "postgres",
                "-c",
                "password_encryption=scram-sha-256",
            )
            for _ in range(60):
                ready = (
                    subprocess.run(
                        [
                            "docker",
                            "exec",
                            cid,
                            "pg_isready",
                            "-h",
                            "127.0.0.1",
                            "-U",
                            "postgres",
                            "-d",
                            "twiggy",
                        ],
                        check=False,
                        capture_output=True,
                        timeout=8,
                    ).returncode
                    == 0
                )
                # During official image initialization its temporary server uses Unix sockets only.
                if ready:
                    break
                time.sleep(1)
            else:
                raise RuntimeError("Disposable database readiness timeout")
            command = [
                "docker",
                "exec",
                "-i",
                cid,
                "sh",
                "-c",
                'PGPASSWORD="$(cat /run/secrets/admin)" exec psql -X -h 127.0.0.1 -U postgres -d twiggy -v ON_ERROR_STOP=1',
            ]
            run(*command, data=b"BEGIN;\n" + schema + b"\nCOMMIT;\n")
            roles = (
                "CREATE ROLE commerce_api LOGIN PASSWORD '"
                + value
                + "' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION;\n"
                "CREATE ROLE catalogue_reader NOLOGIN;\n"
                "REVOKE CREATE ON SCHEMA public FROM PUBLIC;\n"
            ).encode("ascii")
            catalogue_sql = Path("backend/catalogue/001_catalogue.sql").read_bytes()
            check = (
                b"BEGIN;\n"
                + roles
                + grants
                + b"\nCREATE SCHEMA catalogue; SET LOCAL search_path TO catalogue,pg_catalog;\n"
                + catalogue_sql
                + b"\nSET LOCAL search_path TO pg_catalog;\n"
                + Path("backend/commerce/002_cart.sql").read_bytes()
                + b"\n"
                + Path("tests/cart_schema.sql").read_bytes()
                + b"\nROLLBACK;\n"
            )
            if "TG0701_SQL_OK" not in run(*command, data=check):
                raise RuntimeError("Cart schema checks incomplete")
            print("PASS: Cart schema and row policies")
            import hashlib

            expired = hashlib.sha256(b"A" * 43).hexdigest()
            fixture = (
                "INSERT INTO commerce.users(id,is_evaluation) VALUES ('00000000-0000-0000-0000-000000000001',true);"
                "INSERT INTO commerce.sessions(token_digest,user_id,created_at,expires_at) "
                "VALUES (decode('"
                + expired
                + "','hex'),'00000000-0000-0000-0000-000000000001',"
                "now()-interval '2 hours',now()-interval '1 hour');"
            ).encode("ascii")
            run(*command, data=b"BEGIN;\n" + roles + grants + fixture + b"\nCOMMIT;\n")

            import runpy

            reader = Path(td) / "reader"
            reader_value = secrets.token_hex(32)
            reader.write_text(reader_value, encoding="ascii")
            schema = Path("backend/catalogue/001_catalogue.sql").read_text(
                encoding="utf8"
            )
            blob = Path("data/twiggy_genie_v1.zip").read_bytes()
            rows = runpy.run_path("backend/catalogue/store.py")["rows"](blob)
            sql = [
                "BEGIN;",
                "CREATE SCHEMA catalogue;",
                "SET LOCAL search_path TO catalogue,pg_catalog;",
                schema,
            ]

            def escape(v):
                return (
                    str(v)
                    .replace("\\", "\\\\")
                    .replace("\t", "\\t")
                    .replace("\r", "\\r")
                    .replace("\n", "\\n")
                )

            for table, (columns, items) in rows.items():
                sql.append(f"COPY catalogue.{table} ({','.join(columns)}) FROM STDIN;")
                sql.extend("\t".join(map(escape, row)) for row in items)
                sql.append("\\.")
            sql.extend(
                [
                    "ALTER ROLE catalogue_reader LOGIN PASSWORD '"
                    + reader_value
                    + "' NOSUPERUSER NOCREATEDB NOCREATEROLE;",
                    "GRANT USAGE ON SCHEMA catalogue TO catalogue_reader;",
                    "GRANT SELECT ON ALL TABLES IN SCHEMA catalogue TO catalogue_reader;",
                    "COMMIT;",
                ]
            )
            run(*command, data=("\n".join(sql) + "\n").encode("utf8"))
            print("PASS: Seeded disposable database only", flush=True)

            def mount(source, target):
                source = str(Path(source).resolve())
                assert "," not in source
                return [
                    "--mount",
                    "type=bind,source=" + source + ",target=" + target + ",readonly",
                ]

            args = [
                "docker",
                "run",
                "--pull=never",
                "--platform=linux/amd64",
                "--rm",
                "--label",
                label,
                "--network=" + name,
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges:true",
                "--memory=768m",
                "--pids-limit=128",
                "--tmpfs",
                "/tmp:rw,nosuid,nodev,noexec,size=32m,mode=1777",
                "-e",
                "PYTHONPATH=/app",
                "-e",
                "PYTHONDONTWRITEBYTECODE=1",
            ]
            for file in (
                "models.py",
                "auth.py",
                "identity_store.py",
                "identity_api.py",
            ):
                args += mount(
                    "backend/commerce/" + file, "/app/backend/commerce/" + file
                )
            args += mount(
                "backend/catalogue/database.py", "/app/backend/catalogue/database.py"
            )
            args += mount(secret, "/run/secrets/commerce")
            args += mount("scripts/identity_api_probe.py", "/app/identity_api_probe.py")
            args += mount("data/twiggy_genie_v1.zip", "/app/dataset.zip")
            args += [DEV, "python", "-B", "/app/identity_api_probe.py"]
            subprocess.run(args, check=True, timeout=240)
            print("PASS: Isolated authentication and evaluator contract")
            args = args[:-4]
            for path in (
                "backend/commerce/search.py",
                "backend/commerce/commerce_api.py",
                "backend/catalogue/store.py",
                "backend/catalogue/api.py",
                "scripts/commerce_search_probe.py",
            ):
                args += mount(path, "/app/" + path)
            reader_mount = mount(reader, "/run/secrets/reader")
            subprocess.run(
                args
                + reader_mount
                + [DEV, "python", "-B", "/app/scripts/commerce_search_probe.py"],
                check=True,
                timeout=180,
            )
            print("PASS: Authenticated commerce search")
            migration = (
                Path("backend/commerce/002_cart.sql").read_bytes()
                + b"\n"
                + Path("backend/commerce/cart_grants.sql").read_bytes()
            )
            run(*command, data=b"BEGIN;\n" + migration + b"\nCOMMIT;\n")
            for path in (
                "backend/commerce/cart.py",
                "backend/commerce/cart_store.py",
                "scripts/cart_store_probe.py",
            ):
                args += mount(path, "/app/" + path)
            subprocess.run(
                args + [DEV, "python", "-B", "/app/scripts/cart_store_probe.py"],
                check=True,
                timeout=180,
            )
            print("PASS: PostgreSQL cart store and concurrent edits")
            for path in ("backend/commerce/app.py", "scripts/cart_api_probe.py"):
                args += mount(path, "/app/" + path)
            run(
                *command,
                data=b"BEGIN;\n"
                + Path("backend/commerce/003_preview.sql").read_bytes()
                + b"\nCOMMIT;\n",
            )
            preview_args = args.copy()
            for path in (
                "backend/commerce/preview.py",
                "backend/commerce/preview_store.py",
                "scripts/preview_store_probe.py",
            ):
                preview_args += mount(path, "/app/" + path)
            subprocess.run(
                preview_args
                + [DEV, "python", "-B", "/app/scripts/preview_store_probe.py"],
                check=True,
                timeout=180,
            )
            print("PASS: Order preview validation")
            run(
                *command,
                data=b"BEGIN;\n"
                + Path("backend/commerce/004_orders.sql").read_bytes()
                + b"\nCOMMIT;\n",
            )
            order_args = preview_args.copy()
            for path in (
                "backend/commerce/order_store.py",
                "scripts/order_store_probe.py",
            ):
                order_args += mount(path, "/app/" + path)
            subprocess.run(
                order_args + [DEV, "python", "-B", "/app/scripts/order_store_probe.py"],
                check=True,
                timeout=180,
            )
            print("PASS: Transactional placement and replay prevention")
            args = order_args.copy()
            for path in (
                "backend/commerce/lifecycle.py",
                "backend/commerce/tracking_store.py",
            ):
                args += mount(path, "/app/" + path)
            args += mount(reader, "/run/secrets/reader")
            subprocess.run(
                args + [DEV, "python", "-B", "/app/scripts/cart_api_probe.py"],
                check=True,
                timeout=180,
            )
            print("PASS: Authenticated cart HTTP routes")
            args += mount(
                "scripts/order_api_probe.py", "/app/scripts/order_api_probe.py"
            )
            subprocess.run(
                args + [DEV, "python", "-B", "/app/scripts/order_api_probe.py"],
                check=True,
                timeout=180,
            )
            print("PASS: Authenticated order preview and placement HTTP routes")
            run(
                *command,
                data=b"BEGIN;\n"
                + Path("backend/commerce/005_tracking.sql").read_bytes()
                + b"\nCOMMIT;\n",
            )
            tracking_args = order_args.copy()
            for path in (
                "backend/commerce/lifecycle.py",
                "backend/commerce/tracking_store.py",
                "scripts/tracking_store_probe.py",
            ):
                tracking_args += mount(path, "/app/" + path)
            subprocess.run(
                tracking_args
                + [DEV, "python", "-B", "/app/scripts/tracking_store_probe.py"],
                check=True,
                timeout=180,
            )
            print("PASS: Order tracking, ownership and concurrent cancellation")
            run(
                *command,
                data=b"""
                BEGIN;
                DO $$
                DECLARE target uuid;
                BEGIN
                    SELECT id INTO STRICT target FROM commerce.orders WHERE status='PLACED' LIMIT 1;
                    UPDATE commerce.orders SET placed_at=clock_timestamp()-interval '60 seconds' WHERE id=target;
                    UPDATE commerce.orders SET status='CANCELLED' WHERE id=target;
                    IF FOUND THEN RAISE EXCEPTION 'Late cancellation accepted'; END IF;
                END;
                $$;
                ROLLBACK;
            """,
            )
            print("PASS: Database rejected late cancellation")
            tracking_args += mount(
                "scripts/tracking_api_probe.py", "/app/scripts/tracking_api_probe.py"
            )
            subprocess.run(
                tracking_args
                + [DEV, "python", "-B", "/app/scripts/tracking_api_probe.py"],
                check=True,
                timeout=180,
            )
            print("PASS: Authenticated order tracking and cancellation HTTP routes")
            mcp_args = tracking_args.copy() + reader_mount
            mcp_args += mount("backend/genie/swap.py", "/app/backend/genie/swap.py")
            mcp_args += mount(
                "backend/genie/selection.py", "/app/backend/genie/selection.py"
            )
            mcp_args += mount(
                "backend/genie/quantity.py", "/app/backend/genie/quantity.py"
            )
            mcp_args += mount(
                "backend/commerce/gateway.py", "/app/backend/commerce/gateway.py"
            )
            for resource in (
                "backend/genie/site.py",
                "frontend/index.html",
                "frontend/app.js",
                "frontend/style.css",
                "frontend/bowl.svg",
            ):
                mcp_args += mount(resource, "/app/" + resource)
            mcp_args += mount("scripts/mcp_probe.py", "/app/scripts/mcp_probe.py")
            for module in (
                "search_plan",
                "planner",
                "mcp_search",
                "shopping",
                "recommendations",
                "groups",
                "swap_planner",
                "approval",
                "conversation",
                "tool_stream",
                "web",
            ):
                path = f"backend/genie/{module}.py"
                mcp_args += mount(path, "/app/" + path)
            subprocess.run(
                mcp_args + [DEV, "python", "-B", "/app/scripts/mcp_probe.py"],
                check=True,
                timeout=120,
            )
            print("PASS: Authenticated MCP integration")
            if after_mcp is not None:
                after_mcp(mcp_args, DEV, mount)
        finally:
            for kind in ("container", "volume", "network"):
                args = (
                    ["docker", kind, "ls"]
                    + (["-a"] if kind == "container" else [])
                    + ["-q", "--filter", "label=" + label]
                )
                for obj in run(*args).splitlines():
                    run(
                        "docker",
                        kind,
                        "rm",
                        *(["-f"] if kind == "container" else []),
                        obj,
                    )
                assert not run(*args), "Disposable resources remain"
    assert before == run(
        "docker",
        "ps",
        "--no-trunc",
        "-q",
        "--filter",
        "label=com.docker.compose.project=twiggy-catalogue",
    )
    print("PASS: Disposable database removed; existing catalogue services preserved")


if __name__ == "__main__":
    main()
