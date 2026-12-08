# syntax=docker/dockerfile:1.7

FROM registry.server.merlin.xin/library/node:24-alpine AS web
WORKDIR /build/frontend
ENV NEXT_TELEMETRY_DISABLED=1
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
# Next falls back to downloading a native SWC tarball at build time when the
# optional platform package was skipped. Install the matching binary explicitly
# so the build does not depend on that ad-hoc download.
RUN npm ci --no-audit --no-fund \
    && SWC_ABI="$(node -p "process.report.getReport().header.glibcVersionRuntime ? 'gnu' : 'musl'")" \
    && SWC_VERSION="$(node -p "require('next/package.json').version")" \
    && npm install --no-save --no-package-lock --no-audit --no-fund "@next/swc-linux-x64-${SWC_ABI}@${SWC_VERSION}"
COPY frontend/ ./
RUN npm run build

FROM registry.server.merlin.xin/library/python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MH_DATA_DIR=/data

WORKDIR /app
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin app

COPY backend/pyproject.toml backend/README.md ./
COPY backend/app ./app
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
RUN pip install --no-cache-dir .
COPY --from=web /build/frontend/out ./app/web

RUN mkdir -p /data && chown -R app:app /data
USER 10001:10001

EXPOSE 8080 8081 9090
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2).read()"]

CMD ["python", "-m", "app.main"]
