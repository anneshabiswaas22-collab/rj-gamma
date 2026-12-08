# syntax=docker/dockerfile:1.7

FROM python:3.11-slim-trixie AS fastapi-builder

WORKDIR /app/servers/fastapi

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN python -m venv --without-pip /opt/venv \
    && pip install --no-cache-dir uv

COPY servers/fastapi/pyproject.toml servers/fastapi/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv export --frozen --no-dev --no-emit-project -o requirements.txt \
    && uv pip install --python /opt/venv/bin/python -r requirements.txt \
    && rm requirements.txt

COPY servers/fastapi /app/servers/fastapi
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --python /opt/venv/bin/python --no-deps . \
    && cd /tmp \
    && /opt/venv/bin/python -c "from templates.pptx_font_utils import get_static_font_catalog; assert get_static_font_catalog(), 'Packaged font catalog is empty'"
# mem0/spaCy BM25 lemmatization loads en_core_web_sm at runtime; spaCy tries pip to
# download it otherwise. Runtime image has no pip in PATH (--without-pip venv).
COPY vendor/wheels /app/vendor/wheels
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --no-deps --python /opt/venv/bin/python \
    "../../vendor/wheels/en_core_web_sm-3.8.0-py3-none-any.whl"
ENV HF_HOME=/root/.cache/huggingface \
    FASTEMBED_CACHE_PATH=/root/.cache/presenton/fastembed \
    PRESENTON_FASTEMBED_ICON_CACHE_DIR=/root/.cache/presenton/fastembed-icons
# Warm FastEmbed caches into the image (not a BuildKit cache mount, or HF weights would be missing).
COPY servers/fastapi/fastembed_cache /root/.cache/presenton/fastembed-icons
ARG WARM_MEM0_CACHE=false
RUN mkdir -p "$HF_HOME" "$FASTEMBED_CACHE_PATH"
RUN --network=none HF_HUB_OFFLINE=1 /opt/venv/bin/python scripts/warm_fastembed_cache.py --icons-only
RUN if [ "$WARM_MEM0_CACHE" = "true" ]; then /opt/venv/bin/python scripts/warm_fastembed_cache.py; fi


FROM node:22-bookworm-slim AS nextjs-builder

WORKDIR /app/servers/nextjs

ARG NEXT_PUBLIC_MIXPANEL_TOKEN
ENV NEXT_TELEMETRY_DISABLED=1 CYPRESS_INSTALL_BINARY=0

# Match the npm version that supports the frontend lockfile's range overrides.
RUN npm install --global npm@11.16.0

COPY servers/nextjs/package.json servers/nextjs/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci

COPY servers/nextjs /app/servers/nextjs
RUN npm run build \
    && rm -rf .next-build/cache


FROM node:22-bookworm-slim AS assets-builder

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY package.json package-lock.json /app/

RUN mkdir -p /app/document-extraction-liteparse \
    && cp /app/package.json /app/package-lock.json /app/document-extraction-liteparse/ \
    && npm --prefix /app/document-extraction-liteparse ci --omit=dev

COPY electron/resources/document-extraction/liteparse_runner.mjs /app/document-extraction-liteparse/liteparse_runner.mjs
COPY vendor/presenton-export /app/vendor/presenton-export
COPY scripts/sync-presentation-export.cjs /app/scripts/sync-presentation-export.cjs
COPY scripts/run-presentation-export.mjs /app/scripts/run-presentation-export.mjs
COPY scripts/export-permissions.cjs /app/scripts/export-permissions.cjs
RUN rm -rf /app/presentation-export \
    && node /app/scripts/sync-presentation-export.cjs --force


FROM python:3.11-slim-trixie AS runtime
LABEL org.opencontainers.image.title="RJ Gamma" \
      org.opencontainers.image.source="https://github.com/anneshabiswaas22-collab/rj-gamma"

WORKDIR /app

ARG INSTALL_TESSERACT=true

# LiteParse uses Node + @llamaindex/liteparse (same runner as Electron); OCR uses Tesseract.
ENV APP_DATA_DIRECTORY=/app_data \
    TEMP_DIRECTORY=/app_data/runtime \
    EXPORT_PACKAGE_ROOT=/app/presentation-export \
    PRESENTON_APP_ROOT=/app \
    HF_HOME=/root/.cache/huggingface \
    FASTEMBED_CACHE_PATH=/root/.cache/presenton/fastembed \
    PRESENTON_FASTEMBED_ICON_CACHE_DIR=/root/.cache/presenton/fastembed-icons \
    PATH="/opt/venv/bin:${PATH}" \
    NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    START_OLLAMA=false \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium

RUN set -eux; \
    packages="ca-certificates curl nginx fontconfig imagemagick zstd \
    fonts-liberation fonts-noto-core fonts-noto-extra fonts-noto-mono fonts-noto-ui-core fonts-noto-ui-extra \
    fonts-noto-cjk fonts-noto-cjk-extra fonts-noto-color-emoji xdg-utils \
    libasound2t64 libatk-bridge2.0-0t64 libatk1.0-0t64 libatspi2.0-0t64 \
    libcairo2 libcups2t64 libdbus-1-3 libdrm2 libexpat1 libgbm1 \
    libglib2.0-0t64 libgtk-3-0t64 libnspr4 libnss3 libpango-1.0-0 \
    libx11-6 libxcb1 libxcomposite1 libxdamage1 libxext6 libxfixes3 \
    libxkbcommon0 libxrandr2 libxshmfence1 libxss1 libxtst6"; \
    if [ "$INSTALL_TESSERACT" = "true" ]; then packages="$packages tesseract-ocr tesseract-ocr-eng"; fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends $packages chromium chromium-driver; \
    rm -rf /var/lib/apt/lists/*

# Remove any non-Noto fonts that may have been installed as dependencies.
RUN find /usr/share/fonts -type f ! -iname 'Noto*' -delete \
    && find /usr/share/fonts -type d -empty -delete \
    && fc-cache -fsv

COPY --from=node:22-bookworm-slim /usr/local/bin/node /usr/local/bin/node

# Assemble the runtime in one filesystem layer for builders that copy each layer.
RUN --mount=from=fastapi-builder,target=/build/api \
    --mount=from=assets-builder,target=/build/assets \
    --mount=from=nextjs-builder,target=/build/web \
    --mount=type=bind,source=.,target=/build/source \
    set -eux; \
    mkdir -p /app/scripts /app/servers/fastapi /app/servers/nextjs /root/.cache \
      /app_data/exports /app_data/images /app_data/uploads /app_data/fonts \
      /app_data/templates /app_data/pptx-to-html /app_data/pptx-to-json; \
    chmod -R a+rX /app_data; \
    cp -a /build/api/opt/venv /opt/venv; \
    cp -a /build/api/app/servers/fastapi/. /app/servers/fastapi/; \
    cp -a /build/api/root/.cache/huggingface /build/api/root/.cache/presenton /root/.cache/; \
    cp -a /build/source/templates /app/templates; \
    cp -a /build/assets/app/package.json /build/assets/app/document-extraction-liteparse \
      /build/assets/app/presentation-export /app/; \
    cp -a /build/assets/app/scripts/sync-presentation-export.cjs \
      /build/assets/app/scripts/export-permissions.cjs /app/scripts/; \
    cp -a /build/web/app/servers/nextjs/.next-build/standalone/. /app/servers/nextjs/; \
    cp -a /build/web/app/servers/nextjs/public /app/servers/nextjs/public; \
    cp -a /build/web/app/servers/nextjs/.next-build/static /app/servers/nextjs/.next-build/static; \
    cp /build/source/start.js /build/source/LICENSE /build/source/NOTICE /app/; \
    cp /build/source/scripts/presenton-ascii.txt /build/source/scripts/presenton-terminal-banner.mjs \
      /build/source/scripts/user-config-env.cjs /build/source/scripts/run-node-script.mjs /app/scripts/; \
    cp /build/source/nginx.conf /etc/nginx/nginx.conf; \
    test -f /app/presentation-export/runner.mjs; \
    test -f /app/presentation-export/node_modules/@presenton/export-core/dist/index.js

EXPOSE 80
CMD ["node", "/app/start.js"]
