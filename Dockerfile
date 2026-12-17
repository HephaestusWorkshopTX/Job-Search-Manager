# syntax=docker/dockerfile:1

# ── Stage 1: build the React SPA ─────────────────────────────────────────────
FROM node:22-alpine AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ── Stage 2: Python API + built SPA ──────────────────────────────────────────
FROM python:3.12-slim
WORKDIR /srv

# LibreOffice headless converts generated tailored .docx resumes directly to
# PDF so both formats match 1:1; Carlito/Noto/OpenSymbol provide metric-compatible
# coverage for common Word fonts alongside the bundled Overlock fonts below.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libreoffice-writer-nogui \
        fontconfig \
        fonts-crosextra-carlito \
        fonts-noto-core \
        fonts-opensymbol \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY prompts ./prompts
COPY --from=frontend /build/dist ./web

RUN mkdir -p /usr/local/share/fonts/resume \
    && cp /srv/app/assets/*.ttf /usr/local/share/fonts/resume/ \
    && fc-cache -f

ENV DATABASE_URL=sqlite:////data/jobsearch.db \
    WEB_DIR=/srv/web

EXPOSE 3020
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "3020", "--proxy-headers", "--forwarded-allow-ips", "*"]
