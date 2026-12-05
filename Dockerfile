# Mail Safehouse application image: API (serving the web UI) and worker.
# Same image for both; the compose file picks the command.
#
# Build from the repository root:  docker build -t mailsafehouse:dev .
# Runs as UID 10001 with a read-only root filesystem (see deploy/compose.yaml).

# ---- web UI: build static files ---------------------------------------------
FROM docker.io/library/node:24-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- backend: install the package and dependencies into a venv --------------
FROM docker.io/library/python:3.13-slim AS build
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
RUN python -m venv /opt/s365b
COPY backend/pyproject.toml backend/README.md /src/
COPY backend/src /src/src
RUN /opt/s365b/bin/pip install /src

# ---- runtime ------------------------------------------------------------------
FROM docker.io/library/python:3.13-slim
LABEL org.opencontainers.image.title="Mail Safehouse" \
      org.opencontainers.image.description="Self-hosted, modular Microsoft 365 backup" \
      org.opencontainers.image.licenses="Apache-2.0"

ENV PATH=/opt/s365b/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    S365B_REPOSITORY_PATH=/repo \
    S365B_WEB_DIR=/opt/s365b-web

RUN groupadd --system --gid 10001 s365b \
 && useradd --system --uid 10001 --gid s365b --home-dir /nonexistent --shell /usr/sbin/nologin s365b \
 && install -d -o s365b -g s365b -m 0750 /repo

COPY --from=build /opt/s365b /opt/s365b
COPY --from=web /web/dist /opt/s365b-web

USER 10001:10001
WORKDIR /tmp
EXPOSE 8000
ENTRYPOINT ["s365b"]
CMD ["--help"]
