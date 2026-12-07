# Backend API. The frontend has its own file: frontend/Dockerfile.
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
WORKDIR /srv/logpulse
COPY pyproject.toml uv.lock ./
ENV UV_PROJECT_ENVIRONMENT=/srv/venv UV_LINK_MODE=copy
RUN uv sync --frozen --no-dev --no-install-project --extra cursor

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /srv/logpulse
COPY --from=build /srv/venv /srv/venv
COPY app ./app
COPY contracts ./contracts
COPY ml ./ml
COPY scripts ./scripts
ENV PATH=/srv/venv/bin:$PATH PYTHONUNBUFFERED=1
RUN useradd --create-home logpulse && mkdir -p data && chown logpulse data
USER logpulse
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"
# One worker: run progress is held in memory.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
