"""Run with docker compose exec -T app python -m unittest discover -s tests."""

import asyncio
import io
import json
import os
import unittest
import wave
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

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

    def test_invalid_tool_arguments(self):
        helmet = Helmet()
        for action, args in [
            ("set_lights", {}),
            ("set_lights", {"enabled": 1}),
            ("set_lights", {"enabled": True, "other": 0}),
            ("set_lights", None),
            ("close_helmet", {"confirmed": True}),
            ("confirm", {}),
            ("open_helmet", []),
            ("get_helmet_status", {"device": "other"}),
        ]:
            with self.subTest(action=action, args=args):
                self.assertEqual(helmet.run(action, args)["status"], "rejected")
                self.assertIsNone(helmet.pending)
                self.assertFalse(helmet.lights)

    def test_confirmation_cannot_be_reused_or_redirected(self):
        helmet = Helmet()
        helmet.run("open_helmet", {})
        old = helmet.pending.request_id
        helmet.run("close_helmet", {})
        new = helmet.pending.request_id
        self.assertEqual(helmet.confirm("close_helmet", old)["status"], "rejected")
        self.assertEqual(helmet.confirm("open_helmet", new)["status"], "rejected")
        self.assertEqual(helmet.faceplate, "open")
        self.assertEqual(Helmet().confirm("close_helmet", new)["status"], "expired")
        with patch(
            "jarvis.helmet.time.monotonic", return_value=helmet.pending.deadline
        ):
            self.assertEqual(helmet.confirm("close_helmet", new)["status"], "expired")
        self.assertEqual(helmet.faceplate, "open")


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
            # Natural phrasing is outside the offline phrase list.
            self.assertTrue(
                (await turn("Could you switch the eyes off?"))["state"]["lights"]
            )

            async def confirm(request):
                await ws.send(
                    json.dumps(
                        {
                            "type": "confirm",
                            "action": request["action"],
                            "request_id": request["request_id"],
                        }
                    )
                )
                return json.loads(await ws.recv())["state"]

            stale = (await turn("close my helmet"))["state"]["confirmation"]
            await turn("status")
            self.assertEqual((await confirm(stale))["status"], "expired")
            for text, before, after in [
                ("close my helmet", "open", "closed"),
                ("open my helmet", "closed", "open"),
            ]:
                state = (await turn(text))["state"]
                self.assertEqual(
                    (state["status"], state["faceplate"]),
                    ("confirmation_required", before),
                )
                result = await confirm(state["confirmation"])
                self.assertEqual(
                    (result["status"], result["faceplate"]), ("completed", after)
                )
                self.assertEqual(
                    (await confirm(state["confirmation"]))["status"], "expired"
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
            self.assertEqual(len(recordings), 9)
            self.assertTrue(
                all((Path(".data") / r["object_key"]).exists() for r in recordings)
            )
            cost = await db.fetchrow("SELECT * FROM session_costs WHERE id=$1", session)
            self.assertEqual((cost["known_usd"], cost["unpriced_calls"]), (0, 0))
        finally:
            await db.close()
