FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Exact versions with hashes (make lock), so a rebuild never changes a
# library on its own. Our own code is not installed as a package: PYTHONPATH
# lets uvicorn, celery and alembic import `app` from /app.
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock

COPY . .
ENV PYTHONPATH=/app

# Run as an unprivileged user (tracker row 46). Nothing writes under /app at runtime;
# beat's schedule file is in /tmp. The admin panel overrides this with `user: "0:0"` in
# docker-compose.yml because it reads root-only status files on the NUC.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --home-dir /nonexistent app
USER app

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
