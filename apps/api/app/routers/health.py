from __future__ import annotations

import structlog
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from opentelemetry.instrumentation.utils import suppress_instrumentation

router = APIRouter(tags=["health"])
log = structlog.get_logger()


@router.get("/healthz")
async def liveness() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@router.get("/readyz")
async def readiness() -> JSONResponse:
    # Polled by the admin panel and deploys: its database, Redis and storage calls make no
    # telemetry (row 81), like the route itself. The engine is made first, outside: after a
    # restart this is often the first caller, and an engine made with telemetry suppressed
    # never traces a query for the life of the process (12-23).
    from app.core.database import get_engine

    try:
        get_engine()
    except Exception:  # noqa: S110  # the Postgres check below reports it, safely
        pass
    with suppress_instrumentation():
        return await _readiness()


def _head_photos_bucket(bucket: str) -> None:
    # Runs in a pool thread, which doesn't share the request's context.
    from app.core.dependencies import get_s3

    with suppress_instrumentation():
        get_s3().head_bucket(Bucket=bucket)


async def _readiness() -> JSONResponse:
    from app.core.config import get_settings
    from app.core.database import get_engine
    from app.core.dependencies import get_redis

    checks: dict[str, str] = {}
    healthy = True

    # Postgres
    try:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(__import__("sqlalchemy", fromlist=["text"]).text("SELECT 1"))
        checks["postgres"] = "ok"
    except Exception as e:
        log.warning("readiness_check_failed", check="postgres", error=e)
        checks["postgres"] = "error"
        healthy = False

    # Redis
    try:
        r = get_redis()
        await r.ping()
        checks["redis"] = "ok"
    except Exception as e:
        log.warning("readiness_check_failed", check="redis", error=e)
        checks["redis"] = "error"
        healthy = False

    # Photo storage (any S3 server; Garage since tracker row 41)
    try:
        import asyncio
        import concurrent.futures

        settings = get_settings()

        loop = asyncio.get_event_loop()
        with concurrent.futures.ThreadPoolExecutor() as pool:
            await loop.run_in_executor(pool, _head_photos_bucket, settings.s3_bucket_photos)
        checks["storage"] = "ok"
    except Exception as e:
        log.warning("readiness_check_failed", check="storage", error=e)
        checks["storage"] = "error"
        # Storage failure is warning-level: readiness does not fail on it, so a store
        # problem never takes the API off the network. Anything that must know (the
        # storage switch) reads checks.storage itself.

    status_code = 200 if healthy else 503
    return JSONResponse(
        {"status": "ok" if healthy else "degraded", "checks": checks}, status_code=status_code
    )
