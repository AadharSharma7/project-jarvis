import asyncio
import io
import os
import wave
from datetime import timedelta
from pathlib import Path

ROOT = Path(os.getenv("RECORDING_DIR", ".data"))
DAYS = int(os.getenv("RECORDING_DAYS", "30"))


def wav(pcm, rate):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "NONE"))
        out.writeframes(pcm)
    return buf.getvalue()


async def save(conn, session, turn, speaker, data, rate):
    key = f"{session}/{turn}-{speaker}.wav"
    path = ROOT / key
    path.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(path.write_bytes, data)
    try:
        await conn.execute(
            "INSERT INTO recordings VALUES ($1,$2,$3,$4,now()+$5::interval)",
            key,
            turn,
            speaker,
            rate,
            timedelta(days=DAYS),
        )
    except BaseException:
        path.unlink(missing_ok=True)
        raise


async def cleanup(pool):
    while True:
        async with pool.acquire() as conn, conn.transaction():
            for row in await conn.fetch(
                "SELECT object_key FROM recordings WHERE expires_at<=now() FOR UPDATE"
            ):
                (ROOT / row["object_key"]).unlink(missing_ok=True)
                await conn.execute(
                    "DELETE FROM recordings WHERE object_key=$1", row["object_key"]
                )
        await asyncio.sleep(3600)
