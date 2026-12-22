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

# Row 89: the GeoNames town list (CC BY 4.0, https://www.geonames.org/) ships in the image,
# so photo places get town names from the first start. Before COPY, so code changes reuse
# this layer; the worker refreshes the list itself (PLACE_LIST_MAX_AGE_DAYS). A failed
# download must not fail the build: the image then ships without it and the worker
# downloads it within the hour.
RUN mkdir -p /app/data/geonames && cd /app/data/geonames \
    && for f in cities1000.zip admin1CodesASCII.txt countryInfo.txt; do \
         curl -fsSL --max-time 120 -o "$f" "https://download.geonames.org/export/dump/$f" \
           || { echo "GeoNames download failed; shipping without the town list" >&2; rm -f ./*; break; }; \
       done; true

COPY . .
ENV PYTHONPATH=/app

# Run as an unprivileged user (tracker row 46). Nothing writes under /app at runtime;
# beat's schedule file is in /tmp. The admin panel overrides this with `user: "0:0"` in
# docker-compose.yml because it reads root-only status files on the NUC.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --home-dir /nonexistent app
USER app

# Row 81: which build this is, the telemetry's service.version (app/core/telemetry.py).
# In the image, not compose's environment, so a restart, reboot or rollback keeps the right
# one. Set by scripts/nuc/40-update.sh; empty in dev. Last, so a new stamp rebuilds only this.
ARG BUILD_SHA=
ENV PD_BUILD_SHA=${BUILD_SHA}

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
