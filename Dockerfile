FROM python:3.14-slim

# pandoc and LibreOffice headless convert authored Markdown to Word and PDF.
# Adds roughly 450 MB to the image (varies by Debian snapshot).
# The fonts stand in for Calibri, Cambria, Arial, Times New Roman and Aptos in PDF exports,
# as mapped in docker/fonts.conf. They add roughly 11 MB.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        pandoc \
        libreoffice-writer \
        fonts-adobe-sourcesans3 \
        fonts-crosextra-caladea \
        fonts-crosextra-carlito \
        fonts-liberation \
    && rm -rf /var/lib/apt/lists/*
COPY docker/fonts.conf /etc/fonts/local.conf

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PRIVATE_MEDIA_ROOT=/data/documents

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv

WORKDIR /app

# Install dependencies first so code changes do not invalidate this layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .

RUN DJANGO_SECRET_KEY=collectstatic-only python manage.py collectstatic --noinput \
    && useradd --system --uid 1000 --home /app app \
    && mkdir -p /data/documents \
    && chown -R app:app /data

USER app

EXPOSE 8000

ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--access-logfile", "-", "--no-control-socket"]
