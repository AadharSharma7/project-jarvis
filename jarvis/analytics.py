"""Read-only conversation history and estimates from the saved usage ledger."""

from collections import defaultdict
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import AwareDatetime

router = APIRouter(prefix="/api/analytics")
PAGE_SIZE = 10
SESSION = """
    SELECT s.id, s.started_at, s.ended_at, s.config->>'model' AS model,
           CASE WHEN s.config->>'provider' = 'local' THEN 'simulator' ELSE 'live' END AS mode,
           costs.known_usd::text, costs.unpriced_calls, costs.calls,
           (SELECT count(*) FROM turns WHERE session_id=s.id) AS turns,
           (SELECT left(user_text, 100) FROM turns WHERE session_id=s.id
            AND user_text <> '' ORDER BY id LIMIT 1) AS title
    FROM sessions s JOIN session_costs costs ON costs.id=s.id
"""
ENDED = " WHERE s.ended_at IS NOT NULL"
HISTORY_FILTERS = (
    ENDED
    + """
    AND ($1::text IS NULL OR (s.config->>'provider' = 'local') = ($1 = 'simulator'))
    AND ($2::timestamptz IS NULL OR s.started_at >= $2)
    AND ($3::timestamptz IS NULL OR s.started_at < $3)
    AND s.id::text LIKE $4
"""
)


@router.get("/sessions")
async def sessions(
    request: Request,
    mode: Literal["live", "simulator"] | None = None,
    start: AwareDatetime | None = None,
    before: AwareDatetime | None = None,
    session_id: Annotated[str, Query(pattern=r"^[0-9a-fA-F-]{0,36}$")] = "",
    cursor: UUID | None = None,
):
    if start and before and start >= before:
        raise HTTPException(422, "End date must be on or after the start date.")
    async with (
        request.app.state.pool.acquire() as db,
        db.transaction(isolation="repeatable_read", readonly=True),
    ):
        overall = await db.fetchrow("""
            SELECT coalesce(sum(known_usd),0)::text AS known_usd,
                   coalesce(sum(unpriced_calls),0)::bigint AS unpriced_calls,
                   coalesce(sum(calls),0)::bigint AS calls FROM session_costs
        """)
        filters = (mode, start, before, session_id.lower() + "%")
        matched = await db.fetchval(
            "SELECT count(*) FROM sessions s" + HISTORY_FILTERS, *filters
        )
        rows = await db.fetch(
            SESSION
            + HISTORY_FILTERS
            + """
            AND ($6::uuid IS NULL OR (s.started_at, s.id) < (SELECT started_at, id FROM sessions WHERE id=$6))
            ORDER BY s.started_at DESC, s.id DESC LIMIT $5
        """,
            *filters,
            PAGE_SIZE + 1,
            cursor,
        )
    return {
        "overall": dict(overall),
        "sessions": [dict(r) for r in rows[:PAGE_SIZE]],
        "total_pages": (matched + PAGE_SIZE - 1) // PAGE_SIZE,
        "has_more": len(rows) > PAGE_SIZE,
    }


@router.get("/sessions/{session_id}")
async def session(request: Request, session_id: UUID):
    async with (
        request.app.state.pool.acquire() as db,
        db.transaction(isolation="repeatable_read", readonly=True),
    ):
        summary = await db.fetchrow(SESSION + ENDED + " AND s.id=$1", session_id)
        if summary is None:
            raise HTTPException(404, "Conversation not found.")
        turns = await db.fetch(
            """
            SELECT id, user_text, assistant_text, status FROM turns WHERE session_id=$1 ORDER BY id
        """,
            session_id,
        )
        calls = await db.fetch(
            """
            SELECT c.turn_id, c.stage, c.model, c.calculated_usd
            FROM model_calls c JOIN turns t ON t.id=c.turn_id
            WHERE t.session_id=$1 ORDER BY c.turn_id,c.id
        """,
            session_id,
        )
    grouped = defaultdict(list)
    totals = defaultdict(int)
    for call in calls:
        cost = call["calculated_usd"]
        if cost is not None:
            totals[call["turn_id"]] += cost
        grouped[call["turn_id"]].append(
            {
                "stage": call["stage"],
                "model": call["model"],
                "calculated_usd": str(cost) if cost is not None else None,
            }
        )
    return {
        "session": dict(summary),
        "turns": [
            {
                **turn,
                "calls": grouped[turn["id"]],
                "turn_known_usd": str(totals[turn["id"]]),
            }
            for turn in turns
        ],
    }
