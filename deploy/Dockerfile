# syntax=docker/dockerfile:1
#
# Stockwright images (ARCHITECTURE §10). Build from the repository root:
#
#   docker build -f deploy/Dockerfile -t stockwright:local .                  # API / worker / migrate image
#   docker build -f deploy/Dockerfile --target web -t stockwright-web:local .  # SPA + reverse proxy image
#
# Build arguments:
#   INSTALL_TSFM=true   also install the optional foundation-model extra (torch + chronos). Large: on
#                       linux/amd64 the locked torch wheel pulls the CUDA runtime (several GB). Off by default;
#                       without it backtests report the foundation-model family as "unavailable".
#
# The runtime image runs as uid/gid 10001, works with a read-only root filesystem and needs only two writable
# locations: the /var/stockwright volume (artifacts, e-mail outbox, model caches) and a tmpfs on /tmp.

ARG PYTHON_IMAGE=python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.28
ARG NODE_IMAGE=node:24-alpine
ARG NGINX_IMAGE=nginxinc/nginx-unprivileged:1.28-alpine
# Pinning: python by digest, uv by exact release, node and nginx by release line (Dependabot proposes bumps).
# The FROM lines below use these ARGs, which hadolint cannot resolve (DL3006).

# hadolint ignore=DL3006
FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------------------------------------------------------
# Python dependencies and the project, installed into /opt/venv from uv.lock (no dependency groups: no dev or experiment tools).
# ---------------------------------------------------------------------------------------------------------------
# hadolint ignore=DL3006
FROM ${PYTHON_IMAGE} AS builder
ARG INSTALL_TSFM=false
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src

# Dependencies first (cached until pyproject.toml or uv.lock change), then the project itself.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN --mount=type=cache,target=/root/.cache/uv \
    if [ "${INSTALL_TSFM}" = "true" ]; then \
        uv sync --locked --no-default-groups --no-install-project --no-editable --extra tsfm; \
    else \
        uv sync --locked --no-default-groups --no-install-project --no-editable; \
    fi

COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    if [ "${INSTALL_TSFM}" = "true" ]; then \
        uv sync --locked --no-default-groups --no-editable --extra tsfm; \
    else \
        uv sync --locked --no-default-groups --no-editable; \
    fi

# ---------------------------------------------------------------------------------------------------------------
# Frontend bundle: web/package.json + lockfile -> npm ci -> npm run build -> web/dist.
# Only built for the `web` target (BuildKit skips stages the requested target does not need).
# ---------------------------------------------------------------------------------------------------------------
# hadolint ignore=DL3006
FROM ${NODE_IMAGE} AS web-build
WORKDIR /web
ENV CI=true NPM_CONFIG_UPDATE_NOTIFIER=false NPM_CONFIG_FUND=false
COPY web/package.json web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit
COPY web/ ./
RUN npm run build \
    && test -f dist/index.html

# ---------------------------------------------------------------------------------------------------------------
# Static file server and reverse proxy: serves the SPA and forwards /api/ to the api service.
# ---------------------------------------------------------------------------------------------------------------
# hadolint ignore=DL3006
FROM ${NGINX_IMAGE} AS web
COPY deploy/static/nginx.conf /etc/nginx/nginx.conf
COPY deploy/static/security-headers.conf /etc/nginx/stockwright/security-headers.conf
COPY --from=web-build /web/dist/ /usr/share/nginx/html/
USER 101:101
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/nginx-healthz"]

# ---------------------------------------------------------------------------------------------------------------
# Runtime image (default target): `stockwright api | worker | migrate | create-user ...`.
# ---------------------------------------------------------------------------------------------------------------
# hadolint ignore=DL3006
FROM ${PYTHON_IMAGE} AS runtime
ARG INSTALL_TSFM=false

LABEL org.opencontainers.image.title="stockwright" \
      org.opencontainers.image.description="Stockwright API, worker and migration runner" \
      org.opencontainers.image.licenses="Apache-2.0" \
      io.stockwright.tsfm="${INSTALL_TSFM}"

# The artifact and outbox directories are created here so a new named volume mounted on /var/stockwright is
# seeded with them (owned by 10001) on first use.
# libgomp1: OpenMP runtime required by LightGBM. Nothing else is added to the base image. Its version follows the
# digest-pinned base image's Debian release (security updates arrive with base image bumps), hence DL3008.
# hadolint ignore=DL3008
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends libgomp1; \
    rm -rf /var/lib/apt/lists/*; \
    groupadd --system --gid 10001 stockwright; \
    useradd --system --uid 10001 --gid 10001 --no-create-home --home-dir /var/stockwright \
        --shell /usr/sbin/nologin stockwright; \
    install -d -o 10001 -g 10001 -m 0750 /var/stockwright /var/stockwright/artifacts /var/stockwright/outbox

COPY --from=builder /opt/venv /opt/venv
# Migrations are not part of the wheel; `stockwright migrate` finds them through STOCKWRIGHT_MIGRATIONS_DIR.
COPY alembic.ini /app/alembic.ini
COPY migrations/ /app/migrations/
COPY deploy/healthcheck.py /app/deploy/healthcheck.py
# Fail the build if the runtime cannot import the CLI or the native ML libraries (e.g. missing libgomp).
RUN ["/opt/venv/bin/python", "-c", "import lightgbm, statsforecast, stockwright.cli"]

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1 \
    HOME=/var/stockwright \
    XDG_CACHE_HOME=/tmp/.cache \
    NUMBA_CACHE_DIR=/tmp/numba \
    MPLCONFIGDIR=/tmp/matplotlib \
    HF_HOME=/var/stockwright/huggingface \
    HF_HUB_OFFLINE=1 \
    STOCKWRIGHT_MIGRATIONS_DIR=/app/migrations \
    STOCKWRIGHT_ARTIFACT_DIR=/var/stockwright/artifacts \
    STOCKWRIGHT_EMAIL_OUTBOX_DIR=/var/stockwright/outbox

WORKDIR /app
USER 10001:10001
VOLUME ["/var/stockwright"]
EXPOSE 8000

# Mode is detected from the container command (api: GET /api/v1/readyz; worker: database round trip).
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD ["python", "/app/deploy/healthcheck.py"]

ENTRYPOINT ["stockwright"]
CMD ["api", "--host", "0.0.0.0", "--port", "8000"]
