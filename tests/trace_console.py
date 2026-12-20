"""Second browser console for the offline Phoenix smoke test. Run via Compose."""

import asyncio
import math
import os
import struct
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

import asyncpg
from websockets.asyncio.server import serve

import jarvis.app as backend
from jarvis import storage, telemetry
from jarvis.database import connection_options
from jarvis.migrate import check_schema, migrate
from jarvis.providers import Realtime
from tests.realtime_peer import peer


@asynccontextmanager
async def lifespan(app):
    # Isolate scripted usage and recordings from real conversations.
    os.environ["OPENAI_API_KEY"] = "local-protocol-double"
    storage.store = storage.RecordingStore(Path("/tmp/jarvis-test-recordings"), 30)
    pool = await asyncpg.create_pool(
        **connection_options(),
        min_size=1,
        max_size=2,
        server_settings={"search_path": "jarvis_trace_test"},
    )
    async with pool.acquire() as conn:
        await check_schema(conn)
    app.state.pool = pool
    tracing = telemetry.configure()
    try:
        # Same paced 1.2-second tone for buffered and streaming playback checks.
        tone = b"".join(
            struct.pack("<h", round(1800 * math.sin(2 * math.pi * 440 * i / 24000)))
            for i in range(2400)
        )
        script = partial(peer, chunks=(tone,) * 12, chunk_interval=0.1)
        async with serve(script, "127.0.0.1", 0) as mock:
            port = mock.sockets[0].getsockname()[1]
            backend.Realtime = partial(Realtime, endpoint=f"ws://127.0.0.1:{port}")
            yield
    finally:
        if tracing:
            tracing.shutdown()
        await pool.close()


app = backend.app
app.router.lifespan_context = lifespan


async def prepare_database():
    conn = await asyncpg.connect(**connection_options())
    try:
        async with conn.transaction():
            await conn.execute("CREATE SCHEMA IF NOT EXISTS jarvis_trace_test")
            await conn.execute("SET LOCAL search_path TO jarvis_trace_test")
            await migrate(conn)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(prepare_database())
