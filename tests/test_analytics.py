import os
import unittest
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import asyncpg
from fastapi import FastAPI, HTTPException, Request

from jarvis.analytics import session, sessions


class Analytics(unittest.IsolatedAsyncioTestCase):
    async def test_filters_transcript_and_historical_costs(self):
        db = await asyncpg.connect(os.environ["DATABASE_URL"])
        self.addAsyncCleanup(db.close)
        transaction = db.transaction(isolation="repeatable_read")
        await transaction.start()
        self.addAsyncCleanup(transaction.rollback)

        class Pool:
            @asynccontextmanager
            async def acquire(self):
                yield db

        app = FastAPI()
        app.state.pool = Pool()
        request = Request({"type": "http", "app": app})
        previous = (await sessions(request))["overall"]
        live, sim = uuid4(), uuid4()
        for sid, profile in ((live, "openai"), (sim, "simulator")):
            await db.execute(
                """
                INSERT INTO sessions(id,profile_id,config,started_at,ended_at)
                SELECT $1,id,config,'2001-01-02 08:00Z','2001-01-02 08:02Z'
                FROM profiles WHERE id=$2
            """,
                sid,
                profile,
            )
        tid = await db.fetchval(
            """
            INSERT INTO turns(session_id,user_text,assistant_text,status)
            VALUES ($1,'Example request','Example reply','completed') RETURNING id
        """,
            live,
        )
        await db.execute(
            """
            INSERT INTO model_calls(turn_id,provider,model,stage,status,rates,calculated_usd)
            VALUES ($1,'test','test','transcription','completed','{}',0.000225),
                   ($1,'test','test','realtime','interrupted','{}',NULL)
        """,
            tid,
        )
        params = {
            "mode": "live",
            "start": datetime.fromisoformat("2001-01-02T08:00:00Z"),
            "before": datetime.fromisoformat("2001-01-03T08:00:00Z"),
            "session_id": str(live)[:12].upper(),
        }
        page = await sessions(request, **params)
        self.assertEqual([r["id"] for r in page["sessions"]], [live])
        self.assertEqual(page["total_pages"], 1)
        beyond = await sessions(request, cursor=live, **params)
        self.assertEqual(beyond["sessions"], [])
        self.assertEqual(beyond["total_pages"], 1)
        overall = page["overall"]
        self.assertEqual(
            Decimal(overall["known_usd"]) - Decimal(previous["known_usd"]),
            Decimal("0.000225"),
        )
        self.assertEqual(overall["unpriced_calls"], previous["unpriced_calls"] + 1)
        for change in (
            {"mode": "simulator"},
            {"start": datetime.fromisoformat("2001-01-02T08:00:01Z")},
            {
                "before": datetime.fromisoformat("2001-01-02T08:00:00Z"),
                "start": datetime.fromisoformat("2001-01-01T08:00:00Z"),
            },
        ):
            other = await sessions(request, **(params | change))
            self.assertEqual(other["sessions"], [])
            self.assertEqual(other["total_pages"], 0)
            self.assertEqual(other["overall"], overall)
        last, first = sorted([sim, live])
        older = await sessions(
            request, start=params["start"], before=params["before"], cursor=first
        )
        self.assertIn(last, [r["id"] for r in older["sessions"]])
        self.assertNotIn(first, [r["id"] for r in older["sessions"]])
        detail = await session(request, live)
        self.assertEqual(detail["session"]["unpriced_calls"], 1)
        (turn,) = detail["turns"]
        self.assertEqual(
            (turn["user_text"], turn["assistant_text"]),
            ("Example request", "Example reply"),
        )
        self.assertEqual(Decimal(turn["turn_known_usd"]), Decimal("0.000225"))
        self.assertIsNone(turn["calls"][1]["calculated_usd"])
        empty = await session(request, sim)
        self.assertEqual(empty["turns"], [])
        self.assertEqual(empty["session"]["calls"], 0)
        with self.assertRaises(HTTPException) as missing:
            await session(request, uuid4())
        self.assertEqual(missing.exception.status_code, 404)
