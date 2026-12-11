FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder
WORKDIR /src
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv export --frozen --no-dev --extra postgres --no-emit-project --no-hashes -o /dist/requirements.txt \
    && uv build --wheel --out-dir /dist

FROM python:3.12-slim-bookworm
RUN apt-get update \
    && apt-get install -y --no-install-recommends libreoffice-writer-nogui \
    && rm -rf /var/lib/apt/lists/*
COPY --from=builder /dist/ /tmp/dist/
RUN pip install --no-cache-dir -r /tmp/dist/requirements.txt \
    && pip install --no-cache-dir --no-deps /tmp/dist/forrt_notify-*.whl \
    && rm -r /tmp/dist
RUN useradd --uid 10001 --create-home notify
WORKDIR /app
COPY config ./config
COPY alembic ./alembic
COPY alembic.ini ./
RUN mkdir -p /app/data && chown notify:notify /app/data
ENV FORRT_NOTIFY_CONFIG=/app/config/default.toml \
    DATABASE_URL=sqlite:////app/data/notify.db \
    PARSING__SOFFICE_BIN=soffice
USER notify
VOLUME /app/data
ENTRYPOINT ["forrt-notify"]
CMD ["--help"]
