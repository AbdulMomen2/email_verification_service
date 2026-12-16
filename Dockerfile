FROM node:22-bookworm-slim AS frontend-build
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/index.html frontend/report.js frontend/styles.css ./
COPY frontend/src ./src
RUN npm run build

FROM ghcr.io/astral-sh/uv:0.9.7 AS uv
FROM python:3.12-slim-bookworm AS python-build
COPY --from=uv /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.12-slim-bookworm
WORKDIR /app
RUN groupadd --gid 10001 oikko && useradd --uid 10001 --gid oikko --no-create-home oikko
COPY --from=python-build /app/.venv /app/.venv
COPY --from=frontend-build /build/dist /app/frontend/dist
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/readyz', timeout=2).close()"]
CMD ["/app/.venv/bin/uvicorn", "oikko_email.api.app:app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
