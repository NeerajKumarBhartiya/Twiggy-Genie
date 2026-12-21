# Backend dependencies

## Development environment

Twiggy Genie uses Python 3.11 for the backend.
Docker is the recommended development environment
on Windows and Linux.

The development image provides a consistent environment
for the API, PostgreSQL driver and testing tools.
It runs as an unprivileged user.

Run the following commands from the repository root.

## Dependency files

| File | Purpose |
| --- | --- |
| `requirements.in` | Direct application dependencies |
| `requirements-dev.in` | Application dependencies and development tools |
| `requirements-linux-amd64.lock` | Complete Linux AMD64 development environment |
| `requirements-windows.lock` | Complete Windows x86-64 development environment |

Both lock files include transitive dependencies, exact
versions and SHA-256 hashes for the selected wheels.

Use the lock file that matches the target platform.
The Linux lock targets CPython 3.11 on glibc-based systems.

## Build the development image

Docker must be configured to run Linux containers.
The initial build requires access to Docker Hub and PyPI.

    docker build --platform linux/amd64 --target development -t twiggy-genie-backend:dev ./backend

The build downloads binary wheels and verifies their
hashes against the Linux lock. It then installs the
dependencies into an isolated virtual environment
without network access.

This image contains the Python environment and development
tools. Application source code and the official dataset
are excluded from the dependency build.

## Verify the environment

Check that the installed dependencies are compatible.

    docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true twiggy-genie-backend:dev python -m pip --no-cache-dir --disable-pip-version-check check

Check that the PostgreSQL driver loads successfully.

    docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true twiggy-genie-backend:dev python -c "from psycopg import pq; print(pq.__impl__, pq.version())"

The second command should print `binary` followed by
the PostgreSQL client library version. This check can
run without a database server.

See [Dataset validation](../docs/DATASET.md) for the
official archive requirements and validation procedure.

## Optional Windows environment

A native Windows environment can be used for Python
utilities and dataset validation.

Create a virtual environment with Python 3.11.

    py -3.11 -m venv .venv

Install the locked Windows dependencies.

    .\.venv\Scripts\python.exe -m pip --isolated install --require-hashes --only-binary=:all: --index-url https://pypi.org/simple -r backend/requirements-windows.lock

Verify the installation.

    .\.venv\Scripts\python.exe -m pip check

Windows application control policies may prevent native
libraries bundled with the PostgreSQL driver from loading.
Use the Linux development image if this occurs. Keep the
host's security policies enabled.

## Updating dependencies

1. Update the direct dependency declarations.
2. Resolve the complete dependency set for each platform.
3. Verify the selected wheels against PyPI release metadata.
4. Review known vulnerabilities and regenerate the locks.
5. Rebuild the development image and run regression tests.
6. Review changes to direct and transitive dependencies.

Keep dependency updates separate from unrelated changes
so version changes are easy to review.

## Security and deployment

Dependency hashes protect the integrity of selected
distribution files. Security reviews must also cover
the base image and bundled native libraries.

The development image includes testing, linting and
dependency auditing tools. Production releases require
a separate runtime dependency set and image assessment.

The Docker build context is restricted by `.dockerignore`.
Update its allowlist when a build stage needs additional
files. Keep credentials, local environments and raw
datasets outside the build context.
