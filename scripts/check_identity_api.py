"""Test identity API with a disposable database and no exposed ports."""

import os
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

DEV = "sha256:9b4130f587790846091c0713350db0a865f2efe76542990b5937d84611b5b9e4"
DB = "sha256:b5752af98e107997141f8972b6b85059f1dabb796572ff0bbb93b864b4b68e8c"


def run(*args, data=None, timeout=90):
    result = subprocess.run(
        args, input=data, check=False, capture_output=True, timeout=timeout
    )
    if result.returncode:
        raise RuntimeError(
            "Command failed: " + " ".join(args[:3]) + " exit " + str(result.returncode)
        )
    return result.stdout.decode("utf8").strip()


def main():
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
    run("git", "check-ignore", "-q", "--", "local/tg0502-check/result")
    token = secrets.token_hex(12)
    name = "tg0502-" + token
    label = "twiggy.tg0502=" + token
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
    with tempfile.TemporaryDirectory(prefix="tg0502-", dir="local") as td:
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
                    '{{index .Labels "twiggy.tg0502"}}',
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
