import asyncio
import io
import logging
import os
import wave
from datetime import timedelta
from pathlib import Path

import boto3

log = logging.getLogger("jarvis")


def wav(pcm, rate):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "NONE"))
        out.writeframes(pcm)
    return buf.getvalue()


class RecordingStore:
    def __init__(self, root, days, *, bucket="", s3=None):
        if days <= 0:
            raise ValueError("RECORDING_DAYS must be positive")
        self.root = root
        self.retention = timedelta(days=days)
        self.bucket = bucket
        self.s3 = s3

    @classmethod
    def from_env(cls):
        root = Path(os.getenv("RECORDING_DIR", ".data"))
        days = int(os.getenv("RECORDING_DAYS", "30"))
        if os.getenv("AWS_EXECUTION_ENV") != "AWS_ECS_FARGATE":
            return cls(root, days)
        bucket = os.getenv("JARVIS_RECORDINGS_BUCKET", "").strip()
        if not bucket:
            raise ValueError("Fargate requires JARVIS_RECORDINGS_BUCKET")
        return cls(
            root,
            days,
            bucket=bucket,
            s3=boto3.client("s3", region_name=os.getenv("AWS_REGION")),
        )

    def _write(self, key, data):
        if self.s3 is None:
            path = self.root / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        else:
            self.s3.put_object(
                Bucket=self.bucket, Key=key, Body=data, ContentType="audio/wav"
            )

    def _delete(self, key):
        if self.s3 is None:
            (self.root / key).unlink(missing_ok=True)
            return
        # A plain DELETE can leave audio recoverable in a versioned bucket.
        pages = self.s3.get_paginator("list_object_versions").paginate(
            Bucket=self.bucket, Prefix=key
        )
        versions = [
            entry["VersionId"]
            for page in pages
            for field in ("Versions", "DeleteMarkers")
            for entry in page.get(field, [])
            if entry["Key"] == key
        ]
        for version in versions:
            self.s3.delete_object(Bucket=self.bucket, Key=key, VersionId=version)

    async def save(self, conn, session, turn, speaker, data, rate):
        key = f"{session}/{turn}-{speaker}.wav"
        if self.s3 is not None:
            key = "recordings/" + key
        # Reserve the cleanup record before writing bytes. An interruption after
        # PUT can otherwise leave an object with no record of its expiry.
        await conn.execute(
            """INSERT INTO recordings (object_key,turn_id,speaker,sample_rate,expires_at,bucket,stored)
               VALUES ($1,$2,$3,$4,now()+$5::interval,$6,false)
               ON CONFLICT (object_key) DO NOTHING""",
            key,
            turn,
            speaker,
            rate,
            self.retention,
            self.bucket,
        )
        async with conn.transaction():
            row = await conn.fetchrow(
                "SELECT stored FROM recordings WHERE object_key=$1 AND bucket=$2 FOR UPDATE",
                key,
                self.bucket,
            )
            if row is None:
                raise RuntimeError("Recording reservation unavailable")
            if not row["stored"]:
                await asyncio.to_thread(self._write, key, data)
                await conn.execute(
                    "UPDATE recordings SET stored=true WHERE object_key=$1", key
                )

    async def expire(self, pool):
        async with pool.acquire() as conn:
            expired = await conn.fetch(
                "SELECT object_key FROM recordings WHERE expires_at<=now() AND bucket=$1",
                self.bucket,
            )
        for row in expired:
            key = row["object_key"]
            try:
                async with pool.acquire() as conn, conn.transaction():
                    claimed = await conn.fetchval(
                        """SELECT object_key FROM recordings WHERE object_key=$1 AND bucket=$2
                           AND expires_at<=now() FOR UPDATE SKIP LOCKED""",
                        key,
                        self.bucket,
                    )
                    if claimed is not None:
                        await asyncio.to_thread(self._delete, key)
                        await conn.execute(
                            "DELETE FROM recordings WHERE object_key=$1", key
                        )
            except Exception as exc:  # noqa: BLE001 - keep the retention worker running
                log.warning(
                    "Recording expiry failed (%s); will retry", type(exc).__name__
                )

    async def cleanup(self, pool):
        while True:
            try:
                await self.expire(pool)
            except Exception as exc:  # noqa: BLE001 - keep the retention worker running
                log.warning(
                    "Recording expiry scan failed (%s); will retry", type(exc).__name__
                )
            await asyncio.sleep(3600)


store = RecordingStore.from_env()
