"""Test the identity migration in an isolated, disposable PostgreSQL container."""

import os
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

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
    run("git", "check-ignore", "-q", "--", "local/tg0501-check/result")
    token = secrets.token_hex(12)
    name = "tg0501-" + token
    label = "twiggy.tg0501=" + token
    schema = Path("backend/commerce/001_identity.sql").read_bytes()
    tests = Path("tests/identity_schema.sql").read_bytes()
    before = run(
        "docker",
        "ps",
        "--no-trunc",
        "-q",
        "--filter",
        "label=com.docker.compose.project=twiggy-catalogue",
    )
    with tempfile.TemporaryDirectory(prefix="tg0501-", dir="local") as td:
        password = Path(td) / "admin"
        password.write_text(secrets.token_hex(32), encoding="ascii")
        assert "," not in str(password.resolve())
        try:
            volume = run("docker", "volume", "create", "--label", label, name)
            assert (
                volume == name
                and run(
                    "docker",
                    "volume",
                    "inspect",
                    "--format",
                    '{{index .Labels "twiggy.tg0501"}}',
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
                "--network=none",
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
            result = run(*command, data=tests)
            assert "TG0501_SQL_OK" in result
            print(
                "PASS: PostgreSQL identity schema, constraints, ownership, cascade and public-access checks"
            )
        finally:
            for kind in ("container", "volume"):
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
