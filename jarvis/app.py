import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import analytics, storage, telemetry
from .helmet import Helmet
from .pipeline import Turn
from .providers import PROMPT, Demo, Realtime

HERE = Path(__file__).parent
log = logging.getLogger("jarvis")


@asynccontextmanager
async def lifespan(app):
    pool = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=1, max_size=8)
    app.state.pool = pool
    async with pool.acquire() as c, c.transaction():
        await c.execute((HERE / "schema.sql").read_text())
        # This local application runs one process. Recover interrupted sessions on boot.
        await c.execute(
            "UPDATE turns SET status='interrupted',ended_at=now() WHERE status='running'"
        )
        await c.execute(
            "UPDATE model_calls SET status='interrupted',ended_at=now() WHERE status='pending'"
        )
        await c.execute("UPDATE sessions SET ended_at=now() WHERE ended_at IS NULL")
    tracing = telemetry.configure()
    cleaner = asyncio.create_task(storage.cleanup(pool))
    try:
        yield
    finally:
        cleaner.cancel()
        with suppress(asyncio.CancelledError):
            await cleaner
        await pool.close()
        if tracing:
            await asyncio.to_thread(tracing.shutdown)


app = FastAPI(lifespan=lifespan)
app.include_router(analytics.router)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"]
)


@app.get("/api/profiles")
async def profiles():
    rows = await app.state.pool.fetch(
        "SELECT * FROM profiles ORDER BY is_default DESC,id"
    )
    return [
        {
            "id": r["id"],
            **json.loads(r["config"]),
            "default": r["is_default"],
            "available": json.loads(r["config"])["provider"] == "local"
            or bool(os.getenv("OPENAI_API_KEY")),
        }
        for r in rows
    ]


@app.get("/healthz")
async def health():
    return {"database": await app.state.pool.fetchval("SELECT 'ready'::text")}


async def conversation(ws, conn, session, config):
    helmet = Helmet()
    provider = Demo() if config["provider"] == "local" else Realtime(config)
    last_turn = None
    await ws.send_json(
        {"type": "ready", "session": str(session), "state": helmet.result("ready")}
    )
    # Read playback acknowledgements while the turn is still generating audio.
    # Keep database work serialized on the conversation's single connection.
    incoming = asyncio.Queue(maxsize=1)

    async def read_messages():
        try:
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    break
                pcm = message.get("bytes") or b""
                msg = json.loads(message.get("text") or "{}")
                if not isinstance(msg, dict):
                    raise TypeError("Expected control object")
                if msg.get("type") == "playback" and msg.get("event") == "playing":
                    if last_turn and msg.get("turn_id") == last_turn.turn_id:
                        last_turn.trace.browser(
                            "playing", msg.get("send_to_playback_ms")
                        )
                    continue
                await incoming.put((pcm, msg))
        except (WebSocketDisconnect, ValueError, TypeError):
            pass
        except Exception as exc:  # noqa: BLE001 - propagate reader failures to the owning task
            await incoming.put(exc)
            return
        await incoming.put(None)

    streaming = (
        config["provider"] == "openai" and ws.query_params.get("audio") == "pcm16"
    )

    async def send_chunk(turn, chunk, first):
        if first:
            await ws.send_json(
                {"type": "audio_start", "turn_id": turn.turn_id, "rate": 24000}
            )
        await ws.send_bytes(chunk)
        if first:
            turn.trace.sent_audio("streamed")

    reader = asyncio.create_task(read_messages())
    try:
        while (message := await incoming.get()) is not None:
            if isinstance(message, Exception):
                raise message
            pcm, msg = message
            if msg.get("type") == "end":
                break
            if msg.get("type") == "playback":
                if last_turn and msg.get("turn_id") == last_turn.turn_id:
                    last_turn.trace.browser(msg.get("event"))
                continue
            if msg.get("type") == "confirm" and last_turn:
                request = {k: msg.get(k) for k in ("action", "request_id")}
                state = helmet.confirm(**request)
                await last_turn.log_tool("local_confirmation", request, state)
                await ws.send_json({"type": "confirmed", "state": state})
                continue
            text = msg.get("text", "")
            if not (
                4800 <= len(pcm) <= 1440000
                and len(pcm) % 2 == 0
                or not pcm
                and isinstance(text, str)
                and 0 < len(text.strip()) <= 2000
            ):
                await ws.send_json(
                    {
                        "type": "error",
                        "message": "Use 0.1–30 seconds of audio or a short message.",
                    }
                )
                continue
            helmet.pending = None
            tid = await conn.fetchval(
                "INSERT INTO turns(session_id,user_text) VALUES ($1,$2) RETURNING id",
                session,
                text or None,
            )
            turn = Turn(
                conn,
                tid,
                provider,
                helmet,
                send_chunk=send_chunk if streaming else None,
            )
            if last_turn:
                last_turn.trace.end("unacknowledged")
            turn.trace = telemetry.TurnTrace(session, tid, config)
            last_turn = turn
            if turn.trace.include_content and text:
                turn.trace.root.set_attribute("input.value", text)
            try:
                if pcm:
                    await storage.save(
                        conn, session, tid, "user", storage.wav(pcm, 24000), 24000
                    )
                user, reply, output, rate = await turn.run_turn(text, pcm)
                if turn.trace.include_content:
                    turn.trace.root.set_attributes(
                        {"input.value": user, "output.value": reply}
                    )
                playback = storage.wav(output, rate)
                if output:
                    await storage.save(conn, session, tid, "assistant", playback, rate)
                await conn.execute(
                    """UPDATE turns SET user_text=$2,assistant_text=$3,first_audio_ms=$4,
                               ended_at=now(),status='completed' WHERE id=$1""",
                    tid,
                    user,
                    reply,
                    turn.first_audio_ms,
                )
            except Exception as exc:  # noqa: BLE001 - finalize the ledger on any adapter failure
                turn.trace.root.set_attribute("error.type", type(exc).__name__)
                turn.trace.end("failed")
                log.warning("Turn %s failed (%s)", tid, type(exc).__name__)
                await conn.execute(
                    "UPDATE turns SET ended_at=now(),status='failed' WHERE id=$1", tid
                )
                await conn.execute(
                    "UPDATE model_calls SET status='interrupted',ended_at=now() WHERE turn_id=$1 AND status='pending'",
                    tid,
                )
                await ws.send_json(
                    {
                        "type": "error",
                        "message": "Turn failed. Check provider access and start a new session.",
                    }
                )
                break
            cost = await conn.fetchrow(
                "SELECT * FROM session_costs WHERE id=$1", session
            )
            calls = await conn.fetch(
                "SELECT model,stage,calculated_usd FROM model_calls WHERE turn_id=$1 ORDER BY id",
                tid,
            )
            await ws.send_json(
                {
                    "type": "turn",
                    "has_audio": bool(output),
                    "turn_id": tid,
                    "user": user,
                    "reply": reply,
                    "turn_known_usd": str(
                        sum(
                            c["calculated_usd"]
                            for c in calls
                            if c["calculated_usd"] is not None
                        )
                    ),
                    "cost": str(cost["known_usd"]),
                    "unknown": cost["unpriced_calls"],
                    "calls": [
                        {
                            **c,
                            "calculated_usd": str(c["calculated_usd"])
                            if c["calculated_usd"] is not None
                            else None,
                        }
                        for c in calls
                    ],
                    "state": helmet.console_state(),
                }
            )
            if output and not streaming:
                await ws.send_bytes(playback)
                turn.trace.sent_audio()
            elif not output:
                turn.trace.end("no_audio")
    finally:
        reader.cancel()
        with suppress(asyncio.CancelledError):
            await reader
        if last_turn:
            last_turn.trace.end("disconnected")
        await provider.close()


@app.websocket("/ws/{profile}")
async def socket(ws: WebSocket, profile: str):
    origin = urlsplit(ws.headers.get("origin", ""))
    if origin.scheme != "http" or origin.netloc != ws.headers.get("host"):
        await ws.close(code=1008)
        return
    await ws.accept()
    async with app.state.pool.acquire() as conn:
        raw = await conn.fetchval("SELECT config FROM profiles WHERE id=$1", profile)
        config = json.loads(raw) if raw else {}
        if config.get("provider") not in ("local", "openai") or (
            config["provider"] == "openai" and not os.getenv("OPENAI_API_KEY")
        ):
            await ws.send_json(
                {
                    "type": "error",
                    "message": "This profile is unavailable. Check the server configuration.",
                }
            )
            await ws.close(code=1008)
            return
        config["instructions"] = PROMPT
        sid = await conn.fetchval(
            "INSERT INTO sessions(profile_id,config) VALUES ($1,$2) RETURNING id",
            profile,
            json.dumps(config),
        )
        try:
            await conversation(ws, conn, sid, config)
        except (WebSocketDisconnect, TypeError, ValueError):
            pass
        finally:
            await conn.execute("UPDATE sessions SET ended_at=now() WHERE id=$1", sid)


app.mount("/", StaticFiles(directory=HERE / "static", html=True), name="console")
