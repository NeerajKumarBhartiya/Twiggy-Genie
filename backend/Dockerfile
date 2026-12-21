FROM docker.io/library/python@sha256:239247b4474bd06f64928957080b8b3f0e6b889288c1d1c9cbe77ad489628254 AS runtime-base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONNOUSERSITE=1

# Packaging tools belong in the dependency builder.
# The application runtime receives preinstalled dependencies.
RUN set -eu; \
    python -m pip uninstall -y setuptools wheel pip; \
    rm -rf /usr/local/lib/python3.11/ensurepip; \
    test ! -e /usr/local/lib/python3.11/site-packages/setuptools; \
    test ! -e /usr/local/lib/python3.11/site-packages/pip; \
    test ! -e /usr/local/lib/python3.11/site-packages/wheel; \
    test ! -e /usr/local/lib/python3.11/ensurepip

WORKDIR /app

USER 10001:10001

FROM docker.io/library/python@sha256:239247b4474bd06f64928957080b8b3f0e6b889288c1d1c9cbe77ad489628254 AS development-builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

COPY requirements-linux-amd64.lock ./

# Download only the binary distributions approved in the Linux lock.
RUN python -m pip download \
    --index-url https://pypi.org/simple \
    --require-hashes \
    --only-binary=:all: \
    --no-deps \
    --dest /wheels \
    --requirement requirements-linux-amd64.lock

# Install from the verified local wheel collection without network access.
RUN --network=none python -m venv --without-pip /opt/venv && \
    python -m pip --python /opt/venv install \
    --no-index \
    --find-links=/wheels \
    --require-hashes \
    --only-binary=:all: \
    --no-compile \
    --requirement requirements-linux-amd64.lock && \
    /opt/venv/bin/python -m pip check

FROM runtime-base AS development

COPY --from=development-builder /opt/venv /opt/venv

ENV VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:${PATH}"

WORKDIR /app

USER 10001:10001
