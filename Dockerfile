FROM node:22-slim AS frontend-builder
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci || npm install
COPY frontend/ ./
RUN npm run build

FROM mcr.microsoft.com/playwright/python:v1.65.3-noble

# Base image provides Python 3.12 (Ubuntu 24.04) + Playwright Chromium
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HEADLESS=true \
    HF_HOME=/app/data/hf_cache

RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-writer \
    fonts-dejavu \
    fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src/ ./src/
COPY config/ ./config/
COPY --from=frontend-builder /frontend/dist ./frontend/dist

# Install CPU-only PyTorch wheel first (keeps image compact) + JobHunter with Laya ML extra
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu torch && \
    pip install --no-cache-dir -e ".[ml]" && \
    playwright install chromium

EXPOSE 8765

EXPOSE 8000

CMD ["jobhunter", "serve", "--host", "0.0.0.0", "--port", "8000"]
