"""A local service double exercises the paid provider path without a credential."""

import asyncio
import base64
import json
import os
import unittest
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import asyncpg
from websockets.asyncio.server import serve

from jarvis.helmet import Helmet
from jarvis.pipeline import Turn
from jarvis.providers import Realtime


class RealtimeSession(unittest.IsolatedAsyncioTestCase):
    async def test_audio_tool_followup_and_usage(self):
        async def peer(ws):
            async def next_event(kind):
                e = json.loads(await ws.recv())
                self.assertEqual(e["type"], kind)
                return e

            async def emit(kind, **fields):
                await ws.send(json.dumps({"type": kind, **fields}))

            async def response(output, usage):
                await emit(
                    "response.done",
                    response={
                        "id": str(uuid4()),
                        "status": "completed",
                        "usage": usage,
                        "output": output,
                    },
                )

            await next_event("session.update")
            await emit("session.updated")
            await next_event("input_audio_buffer.append")
            await next_event("input_audio_buffer.commit")
            await emit(
                "conversation.item.input_audio_transcription.completed",
                item_id=str(uuid4()),
                transcript="turn on the lights",
                usage={"seconds": 1},
            )
            await next_event("response.create")
            usage = {
                "input_token_details": {
                    "text_tokens": 10,
                    "audio_tokens": 20,
                    "cached_tokens": 0,
                },
                "output_token_details": {"text_tokens": 2, "audio_tokens": 0},
                "total_tokens": 32,
            }
            await response(
                [
                    {
                        "type": "function_call",
                        "call_id": "lights",
                        "name": "set_lights",
                        "arguments": '{"enabled":true}',
                    }
                ],
                usage,
            )
            result = await next_event("conversation.item.create")
            self.assertTrue(json.loads(result["item"]["output"])["lights"])
            await next_event("response.create")
            await emit(
                "response.output_audio.delta",
                delta=base64.b64encode(bytes(4800)).decode(),
            )
            await response(
                [{"type": "message", "content": [{"transcript": "Lights are on."}]}],
                None,
            )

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
