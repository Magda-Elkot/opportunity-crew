# Opportunity Crew: reproducible local runs. Build from the repository root:
#   docker build -f docker/Dockerfile -t opportunity-crew .
FROM python:3.11-slim

# LibreOffice counts CV pages; Liberation fonts have Arial's metrics, so the count is right.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libreoffice-writer-nogui fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    HOME=/tmp/home \
    CREWAI_TRACING_ENABLED=false \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

WORKDIR /app
# Dependencies first, so code changes do not reinstall them.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev \
    # The build ran as root and left uv's cache in HOME; LibreOffice needs a HOME it can write.
    && rm -rf /tmp/home && mkdir -m 1777 /tmp/home

# Not root: files written to the mounted data/ folder belong to the user set in compose.
USER 1000:1000
EXPOSE 8501
CMD ["opportunity-crew", "ui", "--address", "0.0.0.0"]
