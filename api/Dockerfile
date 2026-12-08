# Two images from one codebase (shared models, one lockfile):
#   docker build --target api   -t devops-portal-api   .   (default: the last stage)
#   docker build --target agent -t devops-portal-agent .
# The agent image has no web server, migrations or fake servers; the api image has no reason to
# hold the agent connectors' secrets (the Helm chart mounts them into the agent pod only).

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1     PYTHONUNBUFFERED=1     UV_COMPILE_BYTECODE=1     UV_LINK_MODE=copy     UV_PYTHON_DOWNLOADS=never     UV_PROJECT_ENVIRONMENT=/opt/venv     PATH="/opt/venv/bin:$PATH"

# Keep in step with the uv that writes uv.lock (newer lockfile revisions need a newer uv)
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv

WORKDIR /app
RUN useradd --uid 10001 --no-create-home portal
COPY pyproject.toml uv.lock ./


# --- agent: the diagnosis agent loop, approved changes, connection tests ----------------------
FROM base AS agent
RUN uv sync --locked --no-default-groups --no-install-project && rm /bin/uv
COPY app ./app
USER 10001
CMD ["python", "-m", "app.agent"]


# --- api: FastAPI + the background jobs loop (default target) ---------------------------------
FROM base AS api
RUN uv sync --locked --no-default-groups --group server --no-install-project && rm /bin/uv

COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
COPY scripts ./scripts

RUN mkdir -p /data/attachments && chown 10001:10001 /data/attachments
USER 10001
ENV PORTAL_STORAGE_LOCAL_PATH=/data/attachments

EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
