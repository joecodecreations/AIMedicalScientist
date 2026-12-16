FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN groupadd --system aims && useradd --system --gid aims --create-home aims

COPY pyproject.toml LICENSE README.md aims.toml ./
COPY src ./src

RUN pip install --no-cache-dir . \
    && mkdir -p /app/data /app/reports \
    && chown -R aims:aims /app

USER aims

EXPOSE 8787

CMD ["aims", "serve", "--host", "0.0.0.0", "--port", "8787"]
