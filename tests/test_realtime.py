"""A local service double exercises the paid provider path without a credential."""

import asyncio
import json
import os
import unittest
from decimal import Decimal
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
            async with asyncio.timeout(15), serve(peer, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                provider = Realtime(cfg, endpoint=f"ws://127.0.0.1:{port}")
                try:
                    with patch.dict(os.environ, OPENAI_API_KEY="local-test-only"):
                        result = await Turn(db, tid, provider, Helmet()).run_turn(
                            "", bytes(48000)
                        )
                    self.assertEqual(
                        result,
                        ("turn on the lights", "Lights are on.", bytes(4800), 24000),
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
        finally:
            await transaction.rollback()
            await db.close()
