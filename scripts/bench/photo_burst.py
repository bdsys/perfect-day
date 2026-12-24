"""How long a page of thumbnails takes: the measuring script for photo loading speed.

Runs the API as production does (one uvicorn process) against throwaway Postgres and
Garage containers, then loads N thumbnails the way a browser does: a CORS preflight and
a GET for each, over a limited number of connections. Several checkouts can be compared
in one go; rounds alternate between them, so a busy machine hurts both alike.

    apps/api/.venv/bin/python scripts/bench/photo_burst.py \
        --api before=/path/to/main/apps/api --api after=$PWD/apps/api --conc 100,6

`--conc 100` is a browser asking for everything at once (HTTP/2 through Cloudflare);
`--conc 6` is the web app since thumbnails take turns. `--cpu 20` gives the API that
percentage of one core, to stand in for the slower NUC (needs a systemd user session).
"API CPU" (processor time per photo) is the steadiest number: it does not depend on what
else the machine is doing. Pictures are random bytes and the containers are thrown away.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import signal
import socket
import subprocess
import sys
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

ORIGIN = "http://localhost:3000"
KEY, SECRET = "perfectday-test", "perfectday-test-secret-01"
MIGRATE = (
    "import os; from alembic import command; from alembic.config import Config; "
    "c = Config('alembic.ini'); "
    "c.set_main_option('sqlalchemy.url', os.environ['DATABASE_URL_SYNC']); "
    "command.upgrade(c, 'head')"
)


def percentile_ms(seconds: list[float], p: int) -> float:
    ordered = sorted(seconds)
    return ordered[round(p / 100 * (len(ordered) - 1))] * 1000


class Connection:
    """A bare keep-alive HTTP/1.1 connection, so the client costs next to nothing."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None

    async def request(self, method: str, path: str, headers: dict[str, str]) -> tuple[int, bytes]:
        if self.reader is None or self.writer is None:
            self.reader, self.writer = await asyncio.open_connection("127.0.0.1", self.port)
        lines = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        self.writer.write(f"{method} {path} HTTP/1.1\r\nHost: bench\r\n{lines}\r\n".encode())
        head = (await self.reader.readuntil(b"\r\n\r\n")).decode("latin1").lower().split("\r\n")
        got = dict(line.split(": ", 1) for line in head[1:] if ": " in line)
        if "content-length" in got:
            body = await self.reader.readexactly(int(got["content-length"]))
        else:
            body = b""
            while size := int(await self.reader.readline(), 16):
                body += (await self.reader.readexactly(size + 2))[:-2]
            await self.reader.readexactly(2)
        return int(head[0].split()[1]), body


async def burst(
    port: int, token: str, ids: list[str], conc: int, size: int
) -> tuple[list[float], list[float], float]:
    """Load every photo once; returns preflight times, GET times and the whole burst."""
    free: asyncio.Queue[Connection] = asyncio.Queue()
    for _ in range(conc):
        free.put_nowait(Connection(port))
    preflights: list[float] = []
    gets: list[float] = []

    async def timed(into: list[float], method: str, path: str, headers: dict[str, str]) -> bytes:
        connection = await free.get()
        start = time.perf_counter()
        status, body = await connection.request(method, path, {"Origin": ORIGIN, **headers})
        into.append(time.perf_counter() - start)
        free.put_nowait(connection)
        if status != 200:
            raise SystemExit(f"{method} answered {status}")
        return body

    async def load(photo_id: str) -> None:
        path = f"/v1/photos/{photo_id}?kind=thumb"
        ask = {
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        }
        await timed(preflights, "OPTIONS", path, ask)
        body = await timed(gets, "GET", path, {"Authorization": f"Bearer {token}"})
        if len(body) != size:
            raise SystemExit(f"got {len(body)} bytes, not {size}")

    start = time.perf_counter()
    await asyncio.gather(*(load(photo_id) for photo_id in ids))
    whole = time.perf_counter() - start
    while not free.empty():
        connection = free.get_nowait()
        if connection.writer:
            connection.writer.close()
    return preflights, gets, whole


async def seed(count: int, size: int) -> tuple[list[str], dict[str, str]]:
    """An owner's published entries, 20 photos each, shared with one viewer."""
    from app.core.database import dispose_engine, get_session_factory
    from app.core.photo_crypto import PURPOSE_THUMB, encrypt_stream, generate_dek, wrap_dek
    from app.core.security import create_access_token
    from app.models import Diary, DiaryPermission, Entry, EntryPhoto, Photo, User
    from app.services.photos import put_object_bytes

    ids: list[str] = []
    async with get_session_factory()() as db:
        owner = User(email="owner@example.com")
        viewer = User(email="viewer@example.com")
        db.add_all([owner, viewer])
        await db.flush()
        diary = Diary(
            owner_user_id=owner.id, name="bench", slug="bench", timezone="UTC",
            subject_relation="self",
        )
        db.add(diary)
        await db.flush()
        db.add(DiaryPermission(diary_id=diary.id, user_id=viewer.id, role="viewer"))
        entry = None
        for i in range(count):
            if i % 20 == 0:
                entry = Entry(
                    diary_id=diary.id, entry_date=date(2025, 1, 1) + timedelta(days=i),
                    status="published", created_by="manual",
                )
                db.add(entry)
                await db.flush()
            photo_id, dek = uuid.uuid4(), generate_dek()
            thumb = f"bench/{photo_id}/thumb"
            blob = encrypt_stream(os.urandom(size), dek, PURPOSE_THUMB)
            put_object_bytes(thumb, blob, "application/octet-stream")
            db.add(Photo(
                id=photo_id, user_id=owner.id, s3_key=f"bench/{photo_id}/full",
                thumbnail_s3_key=thumb, mime_type="image/jpeg", bytes=size, source="upload",
                dek_ciphertext=wrap_dek(dek, owner.id), finalized_at=datetime.now(UTC),
            ))
            await db.flush()
            db.add(EntryPhoto(entry_id=entry.id, photo_id=photo_id, position=i % 20))
            ids.append(str(photo_id))
        await db.commit()
        tokens = {
            "owner": create_access_token(owner.id),
            "viewer": create_access_token(viewer.id),
        }
    await dispose_engine()
    return ids, tokens


def start_api(api_dir: str, env: dict[str, str], cpu: int) -> tuple[subprocess.Popen, int]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    command = [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)]
    if cpu:
        limit = ["-p", f"CPUQuota={cpu}%", "-p", "CPUQuotaPeriodSec=10ms"]
        command = ["systemd-run", "--user", "--scope", "-q", *limit, *command]
    api = subprocess.Popen(
        command, cwd=api_dir, env={**env, "PYTHONPATH": api_dir},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )
    for _ in range(600):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            return api, port
        except OSError:
            time.sleep(0.2)
    raise SystemExit("the API did not start")


def cpu_seconds(pid: int) -> float:
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def main() -> None:
    args = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    args.add_argument("--api", action="append", required=True, metavar="NAME=APPS_API_DIR")
    args.add_argument("--photos", type=int, default=160)
    args.add_argument("--size", type=int, default=37_000, help="bytes per thumbnail")
    args.add_argument("--conc", default="100,6", help="connections at once; several with commas")
    args.add_argument("--rounds", type=int, default=3)
    args.add_argument("--cpu", type=int, default=0, help="percent of one core for the API")
    args.add_argument("--who", choices=["owner", "viewer"], default="owner")
    o = args.parse_args()
    apis = dict(pair.split("=", 1) for pair in o.api)
    first = next(iter(apis.values()))

    import yaml
    from testcontainers.core.container import DockerContainer
    from testcontainers.core.wait_strategies import LogMessageWaitStrategy
    from testcontainers.postgres import PostgresContainer

    repo = Path(__file__).resolve().parents[2]
    compose = yaml.safe_load((repo / "docker-compose.yml").read_text())
    garage = (
        DockerContainer(compose["services"]["garage"]["image"])
        .with_exposed_ports(3900)
        .with_volume_mapping(str(repo / "deploy/garage/garage.toml"), "/etc/garage.toml", "ro")
        .with_env("GARAGE_DEFAULT_ACCESS_KEY", KEY)
        .with_env("GARAGE_DEFAULT_SECRET_KEY", SECRET)
        .with_env("GARAGE_DEFAULT_BUCKET", "photos")
        .with_env("GARAGE_RPC_SECRET", "0" * 64)
        .with_env("GARAGE_ADMIN_TOKEN", "bench-admin-token")
        .with_command("/garage server --single-node --default-bucket")
        .waiting_for(LogMessageWaitStrategy("S3 API server listening").with_startup_timeout(30))
    )
    with PostgresContainer("postgres:16-alpine") as pg, garage:
        db = (
            f"{pg.username}:{pg.password}@{pg.get_container_host_ip()}"
            f":{pg.get_exposed_port(5432)}/{pg.dbname}"
        )
        store = f"http://{garage.get_container_host_ip()}:{garage.get_exposed_port(3900)}"
        env = {
            "DATABASE_URL": f"postgresql+asyncpg://{db}",
            "DATABASE_URL_SYNC": f"postgresql://{db}",
            "S3_ENDPOINT_URL": store,
            "S3_ACCESS_KEY": KEY,
            "S3_SECRET_KEY": SECRET,
            "S3_BUCKET_PHOTOS": "photos",
            # Like production: the rate limiter runs, and nothing extra is logged. Loading a
            # photo never touches Redis, so there is none.
            "ENV": "production",
            "CORS_ORIGINS": json.dumps([ORIGIN]),
            "SECRET_KEY": "bench-" * 8,
            "MASTER_SECRET": "ab" * 32,
            "OAUTH_TOKEN_SECRET": "cd" * 32,
            "ACCESS_TOKEN_EXPIRE_MINUTES": "600",
            "OTEL_EXPORTER_OTLP_ENDPOINT": "",
        }
        os.environ.update(env)
        everything = dict(os.environ)
        subprocess.run(
            [sys.executable, "-c", MIGRATE], cwd=first, env={**everything, "PYTHONPATH": first},
            check=True, stderr=subprocess.DEVNULL,
        )
        sys.path.insert(0, first)
        ids, tokens = asyncio.run(seed(o.photos, o.size))
        token = tokens[o.who]

        print(f"{o.photos} thumbnails of {o.size} bytes, {o.rounds} rounds, as {o.who}; in ms")
        for conc in map(int, o.conc.split(",")):
            results: dict[str, tuple[list, list, list, list]] = {n: ([], [], [], []) for n in apis}
            for _ in range(o.rounds):
                for name in random.sample(list(apis), len(apis)):
                    api, port = start_api(apis[name], everything, o.cpu)
                    try:
                        # Imports, storage client and first connection: not what we measure.
                        asyncio.run(burst(port, token, ids[:3], 1, o.size))
                        before = cpu_seconds(api.pid)
                        order = random.sample(ids, len(ids))
                        preflights, gets, whole = asyncio.run(
                            burst(port, token, order, conc, o.size)
                        )
                        cpu = (cpu_seconds(api.pid) - before) / len(ids)
                    finally:
                        os.killpg(api.pid, signal.SIGKILL)
                        api.wait()
                    measured = (preflights, gets, [whole], [cpu])
                    for into, new in zip(results[name], measured, strict=True):
                        into.extend(new)
            for name, (preflights, gets, whole, cpu) in results.items():
                print(
                    f"{conc:4} at once  {name:8}"
                    f"  GET p50 {percentile_ms(gets, 50):6.0f}  p95 {percentile_ms(gets, 95):6.0f}"
                    f"  | preflight p50 {percentile_ms(preflights, 50):5.0f}"
                    f"  p95 {percentile_ms(preflights, 95):5.0f}"
                    f"  | whole page {sum(whole) / len(whole):6.2f} s"
                    f"  | API CPU {sum(cpu) / len(cpu) * 1000:5.1f} ms/photo",
                    flush=True,
                )


if __name__ == "__main__":
    main()
