# Podium in a container. On your own computer it runs without one, see README.md.

FROM node:24-slim AS interface
WORKDIR /podium/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM debian:trixie-slim AS base
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/*

FROM base AS package
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/
# The Python that uv brings has a newer SQLite than Debian. See has_wal_fault in app/cli.py.
ENV UV_PYTHON=3.13 UV_PYTHON_PREFERENCE=only-managed UV_PYTHON_INSTALL_DIR=/opt/python
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /podium
COPY pyproject.toml uv.lock README.md ./
COPY scripts/ scripts/
RUN uv sync --frozen --no-dev --no-install-project --extra hosted --extra python
COPY app/ app/
COPY --from=interface /podium/app/web app/web
RUN uv sync --frozen --no-dev --no-editable --extra hosted --extra python

FROM base
COPY --from=package /opt/python /opt/python
COPY --from=package /podium/.venv /podium/.venv
ENV PATH=/podium/.venv/bin:$PATH PODIUM_DATA_DIR=/data
RUN useradd --home-dir /data podium && install -d -o podium -g podium -m 700 /data
USER podium
VOLUME /data
EXPOSE 7635
# Needs PODIUM_PASSWORD, because others can reach it. Hosted Podium has another command, see infra/ecs.tf.
CMD ["podium", "--no-browser", "--host", "0.0.0.0"]
