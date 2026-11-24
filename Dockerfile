# Build with the sibling yoraito-core checkout as a named context (see docker-compose.yml):
#   docker build --build-context core=../yoraito-core -t yoraito-expenses .
# The web interface is built here, so the repository does not need to commit it.
FROM node:22-slim AS ui
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# vite.config.ts writes to ../src/yoraito_expenses/static, i.e. /build/src/yoraito_expenses/static
RUN npm test && npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    YORAITO_HOME=/data \
    YORAITO_EXPENSES_HOME=/data/expenses

# tesseract is the baseline OCR engine used by the receipt pipeline
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr libglib2.0-0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app \
    && mkdir -p /data && chown app /data

WORKDIR /app
COPY --from=core . /core
RUN pip install --no-cache-dir /core

COPY pyproject.toml README.md ./
COPY src ./src
COPY --from=ui /build/src/yoraito_expenses/static ./src/yoraito_expenses/static
RUN pip install --no-cache-dir ".[ocr,excel]" && pip install --no-cache-dir ".[pdf]"

USER app
VOLUME /data
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8787/api/health', timeout=4)" || exit 1
# 0.0.0.0 is the container's own interface; compose publishes it on the host's loopback only.
CMD ["yoraito-expenses", "serve", "--host", "0.0.0.0", "--port", "8787"]
