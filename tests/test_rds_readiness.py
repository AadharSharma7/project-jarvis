"""Run two independent Jarvis processes against an isolated Postgres schema."""

import asyncio
import json
import os
import socket
import sys
import tempfile
import unittest
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import uuid4

import aiohttp
import asyncpg
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from jarvis.database import connection_options
from jarvis.migrate import MIGRATIONS, check_schema, migrate
from tests.realtime_peer import peer

# Each child uses the real app lifespan and a loopback-only provider.
WORKER = """
import socket, sys, uvicorn
from functools import partial
import jarvis.app as backend
from jarvis.providers import Realtime
backend.Realtime = partial(Realtime, endpoint=sys.argv[2])
uvicorn.run(backend.app, fd=int(sys.argv[1]), log_level="error", access_log=False)
"""


class SharedDatabase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.schema = "jarvis_test_" + uuid4().hex
        self.db = await asyncpg.connect(**connection_options())
        self.addAsyncCleanup(self.db.close)
        await self.db.execute(f"CREATE SCHEMA {self.schema}")
        self.addAsyncCleanup(self.db.execute, f"DROP SCHEMA {self.schema} CASCADE")
        await self.db.execute(f"SET search_path TO {self.schema}")
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.http = await self.enterAsyncContext(aiohttp.ClientSession())

    async def start_worker(self, endpoint):
        url = urlsplit(os.environ["DATABASE_URL"])
        dsn = url._replace(
            query="&".join(filter(None, (url.query, "search_path=" + self.schema)))
        ).geturl()
        env = dict(
            os.environ,
            DATABASE_URL=dsn,
            RECORDING_DIR=self.tmp,
            OPENAI_API_KEY="local-test",
            JARVIS_TRACE_ENDPOINT="",
            JARVIS_TRACE_CONTENT="false",
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                WORKER,
                str(sock.fileno()),
                endpoint,
                pass_fds=(sock.fileno(),),
                env=env,
            )

        async def stop():
            if proc.returncode is None:
                proc.terminate()
            await asyncio.wait_for(proc.wait(), 10)

        self.addAsyncCleanup(stop)
        async with asyncio.timeout(15):
            while proc.returncode is None:
                try:
                    async with self.http.get(
                        f"http://127.0.0.1:{port}/healthz",
                        headers={"Host": "10.0.0.10:8000"},
                    ) as resp:
                        self.assertEqual(resp.status, 200)
                        self.assertEqual(await resp.json(), {"database": "ready"})
                    break
                except aiohttp.ClientConnectionError:
                    await asyncio.sleep(0.05)
            else:
                self.fail(f"Worker exited during startup ({proc.returncode})")
        return port

    async def test_rollover_during_billed_turn(self):
        await migrate(self.db)
        paused, resume = asyncio.Event(), asyncio.Event()

        async def paused_peer(ws):
            class Peer:
                recv = ws.recv

                async def send(self, message):
                    if json.loads(message)["type"] == "response.output_audio.delta":
                        paused.set()
                        await resume.wait()
                    await ws.send(message)

            await peer(Peer())

        async with asyncio.timeout(35), serve(paused_peer, "127.0.0.1", 0) as mock:
            endpoint = f"ws://127.0.0.1:{mock.sockets[0].getsockname()[1]}"
            first = await self.start_worker(endpoint)
            async with connect(
                f"ws://localhost:{first}/ws/openai", origin=f"http://localhost:{first}"
            ) as ws:
                sid = json.loads(await ws.recv())["session"]
                await ws.send(bytes(48000))
                try:
                    await paused.wait()
                    snapshot = """
                        SELECT s.ended_at,t.status AS turn_status,c.id,c.status,c.usage,c.rates,c.calculated_usd
                        FROM sessions s JOIN turns t ON t.session_id=s.id JOIN model_calls c ON c.turn_id=t.id
                        WHERE s.id=$1 ORDER BY c.id
                    """
                    before = await self.db.fetch(snapshot, sid)
                    self.assertEqual(len(before), 3)
                    self.assertIsNone(before[0]["ended_at"])
                    self.assertEqual(before[0]["turn_status"], "running")
                    self.assertEqual(before[-1]["status"], "pending")
                    self.assertEqual(
                        sum(row["calculated_usd"] or 0 for row in before),
                        Decimal("0.000803"),
                    )
                    second = await self.start_worker(endpoint)
                    self.assertEqual(await self.db.fetch(snapshot, sid), before)
                    async with self.http.get(
                        f"http://127.0.0.1:{second}/api/profiles",
                        headers={"Host": "10.0.0.10:8000"},
                    ) as resp:
                        self.assertEqual(resp.status, 400)
                finally:
                    resume.set()
                result = json.loads(await ws.recv())
                self.assertEqual(result["reply"], "Lights are on.")
                self.assertEqual(Decimal(result["cost"]), Decimal("0.000803"))
                self.assertTrue(await ws.recv())  # reply audio
                await ws.send('{"type":"end"}')
                await ws.wait_closed()

    async def test_upgrade_and_abandoned_session(self):
        # Simulate the prior unversioned schema with a legacy active session.
        await self.db.execute(MIGRATIONS[0].read_text())
        legacy = await self.db.fetchval(
            "INSERT INTO sessions(config) VALUES ('{}') RETURNING id"
        )
        with self.assertRaisesRegex(RuntimeError, "migrations are pending"):
            await check_schema(self.db)
        await migrate(self.db)
        await migrate(self.db)
        self.assertEqual(
            await self.db.fetchval("SELECT count(*) FROM jarvis_migrations"),
            len(MIGRATIONS),
        )
        # A released owner lock represents a crashed worker. Only its open rows
        # should be reconciled when the next process starts.
        sid = await self.db.fetchval(
            "INSERT INTO sessions(config,owner_key) VALUES ('{}',1) RETURNING id"
        )
        turn = await self.db.fetchval(
            "INSERT INTO turns(session_id) VALUES ($1) RETURNING id", sid
        )
        await self.db.execute(
            "INSERT INTO model_calls(turn_id,provider,model,stage,rates) VALUES ($1,'test','test','test','{}')",
            turn,
        )
        await self.start_worker("ws://127.0.0.1:1")
        self.assertIsNone(
            await self.db.fetchval("SELECT ended_at FROM sessions WHERE id=$1", legacy)
        )
        self.assertIsNotNone(
            await self.db.fetchval("SELECT ended_at FROM sessions WHERE id=$1", sid)
        )
        self.assertEqual(
            await self.db.fetchval("SELECT status FROM turns WHERE id=$1", turn),
            "interrupted",
        )
        self.assertEqual(
            await self.db.fetchval(
                "SELECT status FROM model_calls WHERE turn_id=$1", turn
            ),
            "interrupted",
        )
