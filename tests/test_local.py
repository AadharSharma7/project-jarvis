"""Run with docker compose exec -T app python -m unittest discover -s tests."""

import asyncio
import io
import json
import os
import unittest
import wave
from decimal import Decimal
from pathlib import Path

import asyncpg
from websockets.asyncio.client import connect

from jarvis.helmet import Helmet
from jarvis.ledger import price


class BillingAndSafety(unittest.TestCase):
    def test_split_cache(self):
        usage = {
            "total_tokens": 116,
            "input_token_details": {
                "text_tokens": 70,
                "audio_tokens": 30,
                "cached_tokens": 40,
                "cached_tokens_details": {"audio_tokens": 10},
            },
            "output_token_details": {"text_tokens": 6, "audio_tokens": 10},
        }
        self.assertEqual(price("gpt-realtime-2.1", usage), Decimal("0.001600"))
        self.assertIsNone(price("gpt-realtime-2.1", {}))

    def test_discussion_and_expired_confirmation(self):
        h = Helmet()
        self.assertEqual(
            h.run("close_helmet", {}, "What if I close my helmet?")["status"],
            "rejected",
        )
        self.assertEqual(h.confirm()["faceplate"], "open")
        h.run("close_helmet", {}, "close my helmet")
        h.pending_until = 0
        self.assertEqual(h.confirm()["status"], "expired")


class LocalSession(unittest.IsolatedAsyncioTestCase):
    async def test_simulated_session(self):
        async with (
            asyncio.timeout(30),
            connect(
                "ws://localhost:8000/ws/simulator", origin="http://localhost:8000"
            ) as ws,
        ):
            session = json.loads(await ws.recv())["session"]

            async def turn(data):
                await ws.send(
                    data if isinstance(data, bytes) else json.dumps({"text": data})
                )
                result = json.loads(await ws.recv())
                self.assertEqual(result["type"], "turn", result)
                with wave.open(io.BytesIO(await ws.recv())) as audio:
                    self.assertGreater(audio.getnframes(), 1000)
                return result

            self.assertTrue((await turn("turn on the lights"))["state"]["lights"])
            self.assertIn(
                "turn on the lights", (await turn("what did I just say?"))["reply"]
            )
            result = await turn("close my helmet")
            self.assertEqual(result["state"]["faceplate"], "open")
            await ws.send('{"type":"confirm"}')
            self.assertEqual(
                json.loads(await ws.recv())["state"]["faceplate"], "closed"
            )
            await turn(bytes(24000))
            await ws.send('{"type":"end"}')
        db = await asyncpg.connect(os.environ["DATABASE_URL"])
        try:
            recordings = await db.fetch(
                """SELECT r.* FROM recordings r JOIN turns t ON t.id=r.turn_id
                                          WHERE session_id=$1::uuid""",
                session,
            )
            self.assertEqual(len(recordings), 5)
            self.assertTrue(
                all((Path(".data") / r["object_key"]).exists() for r in recordings)
            )
            cost = await db.fetchrow("SELECT * FROM session_costs WHERE id=$1", session)
            self.assertEqual((cost["known_usd"], cost["unpriced_calls"]), (0, 0))
        finally:
            await db.close()
