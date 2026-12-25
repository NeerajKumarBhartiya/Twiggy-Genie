FROM docker.io/library/python@sha256:239247b4474bd06f64928957080b8b3f0e6b889288c1d1c9cbe77ad489628254 AS wheels
WORKDIR /build
COPY backend/requirements-linux-amd64.lock lock.txt
RUN python -m pip download --no-cache-dir --only-binary=:all: --no-deps --require-hashes -r lock.txt -d /wheels
# Resolve just the service dependencies from the verified wheel collection.
RUN python -m venv --without-pip /opt/service && \
    python -m pip --python /opt/service install --no-index --find-links=/wheels \
    fastapi uvicorn mcp httpx httpx2 "psycopg[binary]" pydantic email-validator argon2-cffi && \
    python -m pip --python /opt/service check

FROM docker.io/library/python@sha256:239247b4474bd06f64928957080b8b3f0e6b889288c1d1c9cbe77ad489628254
WORKDIR /app
ENV PATH="/opt/service/bin:${PATH}" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=wheels /opt/service /opt/service
COPY backend/production.py backend/
COPY backend/catalogue/ backend/catalogue/
COPY backend/commerce/ backend/commerce/
COPY backend/genie/ backend/genie/
COPY frontend/ frontend/
USER 10001:10001
RUN test -s /etc/ssl/certs/ca-certificates.crt && \
    RENDER_EXTERNAL_HOSTNAME=twiggy-test.onrender.com python -c "import backend.genie.site"
EXPOSE 10000
CMD ["python", "-m", "backend.production"]
