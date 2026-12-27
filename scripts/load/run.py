"""The load test (tracker row 135 item 6): how many people at once the API serves before it
gets slow or fails. See scripts/load/README.md before running it.

Starts throwaway Postgres, Redis and Garage containers and the API on a random port (the way
scripts/bench/photo_burst.py does), seeds made-up accounts, runs scripts/load/visit.js with k6
on this machine (a pinned, checksum-checked copy) against that API, samples the API's memory
and processor time, and writes the findings. Nothing touches the dev stack, its database, or
the NUC.

    apps/api/.venv/bin/python scripts/load/run.py --out /tmp/load-1 [--cpu 40]
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import importlib.util
import io
import json
import os
import signal
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

REPO = Path(__file__).resolve().parents[2]
API_DIR = REPO / "apps" / "api"
NUC_MARKER = Path("/opt/perfect-day/scripts/nuc")
# k6 runs here, not in its container: with Docker Desktop, a container's 127.0.0.1 is Docker's
# own machine, not this one, so it could never reach the API (final review, 2026-12-27).
# The same version as visit.js's header and scripts/tests/load-visit.test.sh's image.
K6_VERSION = "2.4.0"
K6_DIR = f"k6-v{K6_VERSION}-linux-amd64"
K6_URL = f"https://github.com/grafana/k6/releases/download/v{K6_VERSION}/{K6_DIR}.tar.gz"
# From the release's k6-v2.4.0-checksums.txt, checked against the download on 2026-12-27.
K6_SHA256 = "5a5ecf23529ccf93135bc7e5b0c1cd5126ecf5f2672e22eed1556a0ab74abb87"
K6_CACHE = Path.home() / ".cache" / "perfect-day" / "k6"
# Throwaway accounts in throwaway containers: not a secret.
LOAD_PASSWORD = "load-test-only-not-secret"  # noqa: S105


def _module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def refuse_on_nuc() -> None:
    if NUC_MARKER.exists():
        raise SystemExit("refusing: this is the NUC. The load test runs on a laptop only.")


def _download() -> bytes:
    # A fixed https URL.
    with urllib.request.urlopen(K6_URL, timeout=120) as reply:  # noqa: S310
        return reply.read()


def k6_binary(
    cache: Path = K6_CACHE, fetch: Callable[[], bytes] = _download, sha256: str = K6_SHA256
) -> Path:
    """k6, downloaded once into `cache` and refused unless its checksum is the pinned one."""
    binary = cache / K6_DIR / "k6"
    if binary.exists():
        return binary
    data = fetch()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise SystemExit(f"refusing: the k6 download's checksum is not {sha256}")
    cache.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        tar.extract(f"{K6_DIR}/k6", cache, filter="data")
    binary.chmod(0o755)
    return binary


def k6_command(
    binary: Path, port: int, out: Path, scenario: str, peak: int, minutes: int
) -> list[str]:
    return [
        str(binary), "run", "-q",
        "-e", f"BASE=http://127.0.0.1:{port}",
        "-e", f"PEAK={peak}",
        "-e", f"MINUTES={minutes}",
        "-e", f"SCENARIO={scenario}",
        "-e", f"ACCOUNTS={out / 'accounts.json'}",
        "--out", f"json={out / 'points.json'}",
        str(REPO / "scripts" / "load" / "visit.js"),
    ]  # fmt: skip


def api_env(db: str, redis_url: str, store: str, key: str, secret: str) -> dict[str, str]:
    return {
        "DATABASE_URL": f"postgresql+asyncpg://{db}",
        "DATABASE_URL_SYNC": f"postgresql://{db}",
        "REDIS_URL": redis_url,
        "CELERY_BROKER_URL": redis_url,
        "CELERY_RESULT_BACKEND": redis_url,
        "S3_ENDPOINT_URL": store,
        "S3_ACCESS_KEY": key,
        "S3_SECRET_KEY": secret,
        "S3_BUCKET_PHOTOS": "photos",
        "ENV": "production",  # like the NUC: the rate limiters run, nothing extra is logged
        "CORS_ORIGINS": json.dumps(["http://localhost:3000"]),
        "SECRET_KEY": "load-" * 10,
        "MASTER_SECRET": "ab" * 32,
        "OAUTH_TOKEN_SECRET": "cd" * 32,
        "OTEL_EXPORTER_OTLP_ENDPOINT": "",
        # Both limits count per address (and per path), and every k6 person comes from
        # 127.0.0.1, while each family member has their own. Lift them, so a 429 here can
        # only mean something new; production's limits are its own question.
        "RATE_LIMIT_AUTH": "100000/minute",
        "RATE_LIMIT_DEFAULT": "100000/minute",
    }


def preflight(port: int, attempts: int = 60) -> None:
    """One request to /healthz before any load: stop if the API can't be reached."""
    for _ in range(attempts):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as r:  # noqa: S310
                if r.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.5)
    raise SystemExit(f"refusing to run: the API did not answer on 127.0.0.1:{port}/healthz")


async def seed_accounts(
    db: Any, users: int, entries: int = 10, photos: int = 6, size: int = 37_000
) -> list[dict[str, Any]]:
    """Made-up accounts `load-<n>@example.com`, each with one diary of `entries` published
    entries and `photos` photos per entry (random bytes, encrypted and stored like any photo).
    Returns the rows of visit.js's accounts file; photo_ids are in entry order."""
    from app.core.ai_agreement import AI_TERMS_VERSION
    from app.core.photo_crypto import PURPOSE_THUMB, encrypt_stream, generate_dek, wrap_dek
    from app.core.security import hash_password
    from app.models import Diary, Entry, EntryPhoto, Photo, User
    from app.services.photos import put_object_bytes

    now = datetime.now(UTC)
    password_hash = hash_password(LOAD_PASSWORD)
    accounts: list[dict[str, Any]] = []
    for n in range(1, users + 1):
        user = User(
            email=f"load-{n}@example.com",
            password_hash=password_hash,
            email_verified_at=now,
            ai_agreed_at=now,
            ai_agreement_version=AI_TERMS_VERSION,
        )
        db.add(user)
        await db.flush()
        diary = Diary(
            owner_user_id=user.id,
            name=f"Load {n}",
            slug=f"load-{n}",
            timezone="UTC",
            subject_relation="self",
        )
        db.add(diary)
        await db.flush()
        row: dict[str, Any] = {
            "email": user.email,
            "password": LOAD_PASSWORD,
            "diary_id": str(diary.id),
            "entry_ids": [],
            "photo_ids": [],
        }
        for e in range(entries):
            entry = Entry(
                diary_id=diary.id,
                entry_date=date(2025, 1, 1) + timedelta(days=e),
                status="published",
                created_by="manual",
            )
            db.add(entry)
            await db.flush()
            row["entry_ids"].append(str(entry.id))
            for position in range(photos):
                photo_id, dek = uuid.uuid4(), generate_dek()
                thumb = f"load/{photo_id}/thumb"
                put_object_bytes(
                    thumb,
                    encrypt_stream(os.urandom(size), dek, PURPOSE_THUMB),
                    "application/octet-stream",
                )
                db.add(
                    Photo(
                        id=photo_id,
                        user_id=user.id,
                        s3_key=f"load/{photo_id}/full",
                        thumbnail_s3_key=thumb,
                        mime_type="image/jpeg",
                        bytes=size,
                        source="upload",
                        dek_ciphertext=wrap_dek(dek, user.id),
                        finalized_at=now,
                    )
                )
                await db.flush()
                db.add(EntryPhoto(entry_id=entry.id, photo_id=photo_id, position=position))
                row["photo_ids"].append(str(photo_id))
        accounts.append(row)
    await db.commit()
    return accounts


class Sampler(threading.Thread):
    """Once a second: the API's resident memory (MB) and processor seconds, into api.csv."""

    def __init__(self, pid: int, path: Path, cpu_seconds: Any) -> None:
        super().__init__(daemon=True)
        self.pid, self.path, self.cpu_seconds = pid, path, cpu_seconds
        self.stop = threading.Event()
        self.peak_mb = 0.0
        self.cpu = 0.0

    def _rss_mb(self) -> float:
        for line in Path(f"/proc/{self.pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
        return 0.0

    def run(self) -> None:
        start = self.cpu_seconds(self.pid)
        with self.path.open("w", newline="") as f:
            out = csv.writer(f)
            out.writerow(["time", "rss_mb", "cpu_seconds"])
            while not self.stop.wait(1):
                try:
                    rss, cpu = self._rss_mb(), self.cpu_seconds(self.pid) - start
                except (FileNotFoundError, ProcessLookupError):
                    return
                self.peak_mb, self.cpu = max(self.peak_mb, rss), cpu
                out.writerow([f"{time.time():.0f}", f"{rss:.0f}", f"{cpu:.2f}"])


def main(argv: list[str] | None = None) -> None:
    args = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    args.add_argument("--out", type=Path, required=True, help="folder for the results")
    args.add_argument("--peak", type=int, default=30, help="most people at once")
    args.add_argument("--minutes", type=int, default=10, help="length of the visits run")
    args.add_argument("--users", type=int, default=30, help="made-up accounts to seed")
    args.add_argument("--cpu", type=int, default=0, help="percent of one core for the API")
    args.add_argument("--scenario", choices=("visits", "sign-ins"), default="visits")
    o = args.parse_args(argv)
    refuse_on_nuc()

    bench = _module("photo_burst", REPO / "scripts" / "bench" / "photo_burst.py")
    findings = _module("load_findings", REPO / "scripts" / "load" / "findings.py")
    k6 = k6_binary()
    o.out = o.out.resolve()
    o.out.mkdir(parents=True, exist_ok=False)

    import yaml
    from testcontainers.core.container import DockerContainer
    from testcontainers.core.wait_strategies import LogMessageWaitStrategy
    from testcontainers.postgres import PostgresContainer
    from testcontainers.redis import RedisContainer

    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text())["services"]
    garage = (  # as photo_burst.py
        DockerContainer(compose["garage"]["image"])
        .with_exposed_ports(3900)
        .with_volume_mapping(str(REPO / "deploy/garage/garage.toml"), "/etc/garage.toml", "ro")
        .with_env("GARAGE_DEFAULT_ACCESS_KEY", bench.KEY)
        .with_env("GARAGE_DEFAULT_SECRET_KEY", bench.SECRET)
        .with_env("GARAGE_DEFAULT_BUCKET", "photos")
        .with_env("GARAGE_RPC_SECRET", "0" * 64)
        .with_env("GARAGE_ADMIN_TOKEN", "load-admin-token")
        .with_command("/garage server --single-node --default-bucket")
        .waiting_for(LogMessageWaitStrategy("S3 API server listening").with_startup_timeout(30))
    )
    with (
        PostgresContainer(compose["postgres"]["image"]) as pg,
        RedisContainer(compose["redis"]["image"]) as redis,
        garage,
    ):
        db = (
            f"{pg.username}:{pg.password}@{pg.get_container_host_ip()}"
            f":{pg.get_exposed_port(5432)}/{pg.dbname}"
        )
        redis_url = f"redis://{redis.get_container_host_ip()}:{redis.get_exposed_port(6379)}/0"
        store = f"http://{garage.get_container_host_ip()}:{garage.get_exposed_port(3900)}"
        env = api_env(db, redis_url, store, bench.KEY, bench.SECRET)
        os.environ.update(env)
        everything = dict(os.environ)
        # Our own interpreter and migration.
        subprocess.run(  # noqa: S603
            [sys.executable, "-c", bench.MIGRATE],
            cwd=API_DIR,
            env={**everything, "PYTHONPATH": str(API_DIR)},
            check=True,
        )
        sys.path.insert(0, str(API_DIR))

        async def seed() -> list[dict[str, Any]]:
            from app.core.database import dispose_engine, get_session_factory

            async with get_session_factory()() as session:
                rows = await seed_accounts(session, o.users)
            await dispose_engine()
            return rows

        print(f"seeding {o.users} made-up accounts…", flush=True)
        accounts = asyncio.run(seed())
        (o.out / "accounts.json").write_text(json.dumps(accounts))

        api, port = bench.start_api(str(API_DIR), everything, o.cpu)
        sampler = Sampler(api.pid, o.out / "api.csv", bench.cpu_seconds)
        try:
            preflight(port)
            sampler.start()
            print(f"k6: {o.scenario}, up to {o.peak} people, API on port {port}", flush=True)
            # Our own pinned k6, with our own arguments.
            subprocess.run(  # noqa: S603
                k6_command(k6, port, o.out, o.scenario, o.peak, o.minutes), check=True
            )
        finally:
            sampler.stop.set()
            if sampler.is_alive():
                sampler.join(5)
            try:
                os.killpg(api.pid, signal.SIGTERM)  # start_api starts it in its own group
                api.wait(10)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                os.killpg(api.pid, signal.SIGKILL)

    points, vus_by_time = findings.read_k6_json(o.out / "points.json")
    f = findings.analyse(points, vus_by_time)
    per_request = sampler.cpu / f.requests * 1000 if f.requests else 0.0
    text = "\n".join(
        [
            f"# Load test: {o.scenario}, up to {o.peak} people, cpu cap {o.cpu or 'none'}",
            "",
            findings.markdown(f),
            f"API peak memory: {sampler.peak_mb:.0f} MB. Processor: {sampler.cpu:.1f} s in all, "
            f"{per_request:.1f} ms per request.",
            "",
        ]
    )
    (o.out / "findings.md").write_text(text)
    print(text)
    trouble = findings.problems(f)
    if trouble:
        raise SystemExit("these numbers can't be trusted: " + "; ".join(trouble))


if __name__ == "__main__":
    main()
