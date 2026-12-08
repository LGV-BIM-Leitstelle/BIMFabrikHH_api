# BIMFabrikHH API Dockerfile
# Copyright (C) 2025 Freie und Hansestadt Hamburg, Landesbetrieb Geoinformation und Vermessung
# BIM-Leitstelle, Ahmed Salem <ahmed.salem@gv.hamburg.de>

# ---- Base image ----
FROM python:3.11-slim AS base

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    POETRY_VERSION=1.8.3 \
    DOCKER_CONTAINER=true

# Install system dependencies (including GDAL for rasterio)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    build-essential \
    libpq-dev \
    git \
    sed \
    libgdal-dev \
    gdal-bin \
    && rm -rf /var/lib/apt/lists/*

# Set GDAL environment variables for rasterio build
ENV GDAL_CONFIG=/usr/bin/gdal-config

# Install Poetry
RUN curl -sSL https://install.python-poetry.org | python3 - && \
    ln -s /root/.local/bin/poetry /usr/local/bin/poetry

# ---- Project setup stage ----
FROM base AS builder

WORKDIR /app

# Install from the lock file before copying application code so a code change
# does not invalidate this layer. package-mode is false, so Poetry only needs
# pyproject.toml and poetry.lock here. Dependencies come from PyPI.
COPY pyproject.toml poetry.lock ./
RUN poetry config virtualenvs.create false \
    && poetry install --no-interaction --no-ansi --only main

COPY src ./src
COPY static ./static
COPY templates ./templates
COPY main.py ./
COPY env.example ./.env
COPY scripts ./scripts


# ---- Final stage ----
FROM base AS final

ENV REDIS_HOST=redis \
    REDIS_PORT=6379 \
    REDIS_DB=0

WORKDIR /app

# Copy installed packages and source code from builder
COPY --from=builder /usr/local/lib/python3.11 /usr/local/lib/python3.11
COPY --from=builder /app /app

# Create necessary directories and set proper permissions
RUN mkdir -p /app/logs /app/output /app/temp_files /app/database \
    && chmod +x /app/scripts/*.sh \
    && chmod +x /app/main.py

# Expose port
EXPOSE 8083

# Set the default command 
ENTRYPOINT ["python", "main.py"]
CMD []

