"""A local service double exercises the paid provider path without a credential."""

import asyncio
import json
import os
import unittest
from decimal import Decimal
from functools import partial
from unittest.mock import patch

import asyncpg
from websockets.asyncio.server import serve

from jarvis.helmet import Helmet
from jarvis.pipeline import Turn
from jarvis.providers import Realtime
from tests.realtime_peer import peer


class RealtimeSession(unittest.IsolatedAsyncioTestCase):
    async def test_audio_tool_followup_and_usage(self):
        db = await asyncpg.connect(os.environ["DATABASE_URL"])
        transaction = db.transaction()
        await transaction.start()
        try:
            cfg = json.loads(
                await db.fetchval("SELECT config FROM profiles WHERE id='openai'")
            )
            sid = await db.fetchval(
                "INSERT INTO sessions(profile_id,config) VALUES ('openai',$1) RETURNING id",
                json.dumps(cfg),
            )
            tid = await db.fetchval(
                "INSERT INTO turns(session_id) VALUES ($1) RETURNING id", sid
            )
            chunks = (bytes(2400), b"\0\1" * 1200)
            received = []

            async def receive_chunk(turn, data, first):
                self.assertEqual(first, not received)
                received.append(data)
                self.assertIsNone(turn.result)

            script = partial(peer, chunks=chunks)
            async with asyncio.timeout(15), serve(script, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                provider = Realtime(cfg, endpoint=f"ws://127.0.0.1:{port}")
                try:
                    with patch.dict(os.environ, OPENAI_API_KEY="local-test-only"):
                        turn = Turn(
                            db, tid, provider, Helmet(), send_chunk=receive_chunk
                        )
                        result = await turn.run_turn("", bytes(48000))
                    self.assertEqual(received, list(chunks))
                    self.assertEqual(
                        result,
                        (
                            "Could you switch the eyes on?",
                            "Lights are on.",
                            b"".join(chunks),
                            24000,
                        ),
                    )
                    cost = await db.fetchrow(
                        "SELECT * FROM session_costs WHERE id=$1", sid
                    )
                    self.assertEqual(
                        (cost["calls"], cost["known_usd"], cost["unpriced_calls"]),
                        (3, Decimal("0.000803"), 1),
                    )
                finally:
                    await provider.close()
            helmet = Helmet()
            for action, words, before, after in [
                ("close_helmet", "Lower the visor, please.", "open", "closed"),
                ("open_helmet", "Would you lift the visor?", "closed", "open"),
            ]:
                script = partial(
                    peer,
                    transcript=words,
                    action=action,
                    args={},
                    outcome="confirmation_required",
                    reply="Please confirm.",
                )
                async with asyncio.timeout(15), serve(script, "127.0.0.1", 0) as server:
                    port = server.sockets[0].getsockname()[1]
                    provider = Realtime(cfg, endpoint=f"ws://127.0.0.1:{port}")
                    try:
                        with patch.dict(os.environ, OPENAI_API_KEY="local-test-only"):
                            await Turn(db, tid, provider, helmet).run_turn(
                                "", bytes(48000)
                            )
                        self.assertEqual(helmet.faceplate, before)
                        request = helmet.console_state()["confirmation"]
                        self.assertEqual(request["action"], action)
                        self.assertEqual(
                            helmet.confirm(action, request["request_id"])["faceplate"],
                            after,
                        )
                    finally:
                        await provider.close()
        finally:
            await transaction.rollback()
            await db.close()
