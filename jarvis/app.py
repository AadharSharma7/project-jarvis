import asyncio
import json
import logging
import os
import re
import traceback
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import asyncpg
from fastapi import (
    FastAPI,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import analytics, storage, telemetry
from .auth import OwnerAuth, OwnerOnly
from .database import connection_options
from .helmet import Helmet
from .migrate import check_schema
from .pipeline import Turn
from .providers import PROMPT, Demo, Realtime

HERE = Path(__file__).parent
log = logging.getLogger("jarvis")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")


def public_origin(value):
    if not value:
        return None
    origin = value.lower().removesuffix("/")
    if not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]+)?", origin):
        raise ValueError(
            "JARVIS_PUBLIC_ORIGIN must be an HTTPS origin with a hostname and optional port"
        )
    url = urlsplit(origin)
    port = url.port
    return f"https://{url.hostname}:{port}" if port not in (None, 443) else f"https://{url.hostname}"


PUBLIC_ORIGIN = public_origin(os.getenv("JARVIS_PUBLIC_ORIGIN"))
OWNER_AUTH = OwnerAuth.from_env(PUBLIC_ORIGIN)


def allowed_socket_origin(origin, host, configured_origin):
    # TrustedHostMiddleware has already validated the Host header.
    host = host.lower()
    hostname = re.sub(r":[0-9]+$", "", host)
    if hostname in LOCAL_HOSTS and origin == f"http://{host}":
        return True
    return (
        origin == configured_origin
        and f"https://{host.removesuffix(':443')}" == configured_origin
    )


def log_turn_failure(session, tid, stage, exc):
    # Exception messages, notes, source lines and locals may contain credentials.
    # Use only code locations and types, including the cause of wrapped timeouts.
    error_type = type(exc).__name__
    chain = []
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        lines = ["Traceback (most recent call last):"]
        for frame, lineno in traceback.walk_tb(exc.__traceback__):
            code = frame.f_code
            lines.append(
                f'  File "{code.co_filename}", line {lineno}, in {code.co_name}'
            )
        lines.append(type(exc).__name__)
        chain.append("\n".join(lines))
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    log.error(
        "Turn %s failed (%s) stage=%s session=%s\n%s",
        tid,
        error_type,
        stage,
        session,
        "\n\nDuring exception propagation:\n\n".join(reversed(chain)),
    )


async def recover_abandoned(conn):
    async with conn.transaction():
        rows = await conn.fetch("""
            SELECT id FROM sessions WHERE ended_at IS NULL AND owner_key IS NOT NULL
              AND pg_try_advisory_xact_lock(owner_key) FOR UPDATE SKIP LOCKED
        """)
        if rows:
            ids = [row["id"] for row in rows]
            await conn.execute("""
                UPDATE model_calls c SET status='interrupted',ended_at=now() FROM turns t
                WHERE c.turn_id=t.id AND t.session_id=ANY($1::uuid[]) AND c.status='pending'
            """, ids)
            await conn.execute("""
                UPDATE turns SET status='interrupted',ended_at=now()
                WHERE session_id=ANY($1::uuid[]) AND status='running'
            """, ids)
            await conn.execute("UPDATE sessions SET ended_at=now() WHERE id=ANY($1::uuid[])", ids)


@asynccontextmanager
async def lifespan(app):
    async with asyncpg.create_pool(**connection_options(), min_size=1, max_size=8) as pool:
        app.state.pool = pool
        async with pool.acquire() as conn:
            await check_schema(conn)
            await recover_abandoned(conn)
        tracing = telemetry.configure()
        cleaner = asyncio.create_task(storage.store.cleanup(pool))
        try:
            yield
        finally:
            cleaner.cancel()
            with suppress(asyncio.CancelledError):
                await cleaner
            if tracing:
                await asyncio.to_thread(tracing.shutdown)


class BrowserHostMiddleware(TrustedHostMiddleware):
    async def __call__(self, scope, receive, send):
        # The ALB probes the task IP. Only this exact, read-only route is host-independent.
        if scope["type"] == "http" and scope["method"] == "GET" and scope["path"] == "/healthz":
            return await self.app(scope, receive, send)
        return await super().__call__(scope, receive, send)


app = FastAPI(lifespan=lifespan)
app.include_router(analytics.router)
allowed_hosts = list(LOCAL_HOSTS)
if PUBLIC_ORIGIN:
    allowed_hosts.append(urlsplit(PUBLIC_ORIGIN).hostname)
if OWNER_AUTH:
    app.add_middleware(OwnerOnly, auth=OWNER_AUTH)
app.add_middleware(
    BrowserHostMiddleware,
    allowed_hosts=allowed_hosts,
    www_redirect=False,
)


@app.get("/api/profiles")
async def profiles(response: Response):
    if OWNER_AUTH:
        response.headers["X-Jarvis-Auth"] = "cognito"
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


@app.post("/logout")
async def logout(request: Request):
    if not OWNER_AUTH or request.headers.get("origin") != PUBLIC_ORIGIN:
        raise HTTPException(403)
    query = urlencode({"client_id": OWNER_AUTH.client, "logout_uri": PUBLIC_ORIGIN + "/signed-out"})
    response = RedirectResponse(f"https://{OWNER_AUTH.login_domain}/logout?{query}", status_code=303)
    # ALB can split its default session cookie into numbered shards.
    for name in request.cookies:
        if re.fullmatch(r"AWSELBAuthSessionCookie(?:-[0-9]+)?", name):
            response.delete_cookie(name, secure=True, httponly=True)
    response.headers["Cache-Control"] = "no-store"
    return response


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
            tid = None
            turn = None
            try:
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
                if pcm:
                    turn.stage = "save_user_audio"
                    await storage.store.save(
                        conn, session, tid, "user", storage.wav(pcm, 24000), 24000
                    )
                turn.stage = "pipeline"
                user, reply, output, rate = await turn.run_turn(text, pcm)
                if turn.trace.include_content:
                    turn.trace.root.set_attributes(
                        {"input.value": user, "output.value": reply}
                    )
                turn.stage = "save_reply_audio"
                playback = storage.wav(output, rate)
                if output:
                    await storage.store.save(conn, session, tid, "assistant", playback, rate)
                turn.stage = "finalize_turn"
                await conn.execute(
                    """UPDATE turns SET user_text=$2,assistant_text=$3,first_audio_ms=$4,
                               ended_at=now(),status='completed' WHERE id=$1""",
                    tid,
                    user,
                    reply,
                    turn.first_audio_ms,
                )
                turn.stage = "load_costs"
                cost = await conn.fetchrow(
                    "SELECT * FROM session_costs WHERE id=$1", session
                )
                calls = await conn.fetch(
                    "SELECT model,stage,calculated_usd FROM model_calls WHERE turn_id=$1 ORDER BY id",
                    tid,
                )
                turn.stage = "deliver_reply"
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
            except asyncio.CancelledError:
                if tid is not None:
                    await conn.execute(
                        "UPDATE turns SET ended_at=now(),status='interrupted' WHERE id=$1 AND status='running'", tid
                    )
                    await conn.execute(
                        "UPDATE model_calls SET ended_at=now(),status='interrupted' WHERE turn_id=$1 AND status='pending'", tid
                    )
                raise
            except Exception as exc:  # noqa: BLE001 - record the failure before cleanup
                log_turn_failure(
                    session, tid, turn.stage if turn else "create_turn", exc
                )
                if turn and turn.trace:
                    turn.trace.root.set_attribute("error.type", type(exc).__name__)
                    turn.trace.end("failed")
                if tid is not None:
                    try:
                        await conn.execute(
                            "UPDATE turns SET ended_at=now(),status='failed' WHERE id=$1 AND status='running'",
                            tid,
                        )
                        await conn.execute(
                            "UPDATE model_calls SET status='interrupted',ended_at=now() WHERE turn_id=$1 AND status='pending'",
                            tid,
                        )
                    except Exception as cleanup_error:  # noqa: BLE001 - keep diagnostics credential-safe
                        log_turn_failure(session, tid, "failure_cleanup", cleanup_error)
                if not isinstance(exc, WebSocketDisconnect):
                    try:
                        await ws.send_json(
                            {
                                "type": "error",
                                "message": "Turn failed. Check provider access and start a new session.",
                            }
                        )
                    except WebSocketDisconnect:
                        pass
                    except Exception as delivery_error:  # noqa: BLE001 - avoid exposing the original exception chain
                        log_turn_failure(session, tid, "deliver_error", delivery_error)
                break
    finally:
        reader.cancel()
        with suppress(asyncio.CancelledError):
            await reader
        if last_turn:
            last_turn.trace.end("disconnected")
        await provider.close()


@app.websocket("/ws/{profile}")
async def socket(ws: WebSocket, profile: str):
    origins = ws.headers.getlist("origin")
    if len(origins) != 1 or not allowed_socket_origin(
        origins[0], ws.headers.get("host", ""), PUBLIC_ORIGIN
    ):
        await ws.close(code=1008)
        return
    await ws.accept()
    deadline = asyncio.timeout_at(ws.scope.get("jarvis.auth_deadline"))
    try:
        async with deadline:
            await run_session(ws, profile)
    except TimeoutError:
        if not deadline.expired():
            raise
        await ws.close(code=1008, reason="Sign-in expired")


async def run_session(ws, profile):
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
        sid = uuid4()
        owner_key = int.from_bytes(sid.bytes[:8], "big", signed=True)
        # The socket owns this pooled connection for its entire lifetime. Acquire
        # the lock before the session becomes visible to another worker.
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_lock($1::bigint)", owner_key)
            await conn.execute(
                "INSERT INTO sessions(id,profile_id,config,owner_key) VALUES ($1,$2,$3,$4)",
                sid, profile, json.dumps(config), owner_key,
            )
        try:
            await conversation(ws, conn, sid, config)
        except (WebSocketDisconnect, TypeError, ValueError):
            pass
        finally:
            await conn.execute("UPDATE sessions SET ended_at=now() WHERE id=$1", sid)
            await conn.execute("SELECT pg_advisory_unlock($1::bigint)", owner_key)


app.mount("/", StaticFiles(directory=HERE / "static", html=True), name="console")
