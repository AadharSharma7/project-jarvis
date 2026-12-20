import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import asyncpg
import boto3
from botocore.stub import Stubber

from jarvis.storage import RecordingStore, wav


class RecordingRetention(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conn = await asyncpg.connect(os.environ["DATABASE_URL"])
        self.addAsyncCleanup(self.conn.close)
        # Shadow the deployed schema for these tests, including existing defaults.
        await self.conn.execute(
            "CREATE TEMP TABLE recordings (LIKE public.recordings INCLUDING ALL)"
        )
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.session = uuid4()
        self.audio = wav(bytes(4800), 24000)

    @asynccontextmanager
    async def acquire(self):
        yield self.conn

    async def expire_user(self):
        await self.conn.execute(
            "UPDATE recordings SET expires_at=now()-interval '1 second' WHERE speaker='user'"
        )

    async def test_compose_defaults_and_local_retention(self):
        with (
            patch.dict(
                os.environ,
                {
                    "RECORDING_DIR": str(self.root),
                    "JARVIS_RECORDINGS_BUCKET": "ignored-locally",
                },
                clear=True,
            ),
            patch(
                "jarvis.storage.boto3.client",
                side_effect=AssertionError("unexpected AWS client"),
            ),
        ):
            store = RecordingStore.from_env()
        for speaker in ("user", "assistant"):
            await store.save(self.conn, self.session, 1, speaker, self.audio, 24000)
        path = self.root / str(self.session)
        self.assertEqual((path / "1-user.wav").read_bytes(), self.audio)
        self.assertEqual(
            await self.conn.fetchval(
                "SELECT count(*) FROM recordings WHERE stored AND bucket='' AND "
                "expires_at BETWEEN now()+interval '30 days' - interval '1 minute' AND now()+interval '30 days'"
            ),
            2,
        )
        await self.expire_user()
        await store.expire(self)
        self.assertFalse((path / "1-user.wav").exists())
        self.assertEqual((path / "1-assistant.wav").read_bytes(), self.audio)
        self.assertEqual(await self.conn.fetchval("SELECT count(*) FROM recordings"), 1)

    async def test_fargate_upload_and_retention_retry(self):
        bucket = "jarvis-recording-test"
        client = boto3.client(
            "s3",
            region_name="us-west-2",
            aws_access_key_id="test",
            aws_secret_access_key="test",
        )
        with (
            patch.dict(
                os.environ,
                {
                    "AWS_EXECUTION_ENV": "AWS_ECS_FARGATE",
                    "JARVIS_RECORDINGS_BUCKET": bucket,
                    "RECORDING_DIR": str(self.root),
                },
                clear=True,
            ),
            patch("jarvis.storage.boto3.client", return_value=client),
        ):
            store = RecordingStore.from_env()
        key = f"recordings/{self.session}/2-user.wav"
        listing = {"Bucket": bucket, "Prefix": key}
        deletion = {"Bucket": bucket, "Key": key, "VersionId": "test-version"}
        put = {
            "Bucket": bucket,
            "Key": key,
            "ContentType": "audio/wav",
            "Body": self.audio,
        }
        with Stubber(client) as s3:
            s3.add_client_error(
                "put_object",
                "ServiceUnavailable",
                http_status_code=503,
                expected_params=put,
            )
            with self.assertRaises(client.exceptions.ClientError):
                await store.save(self.conn, self.session, 2, "user", self.audio, 24000)
            self.assertFalse(await self.conn.fetchval("SELECT stored FROM recordings"))
            s3.add_response("put_object", {"VersionId": "test-version"}, put)
            await store.save(self.conn, self.session, 2, "user", self.audio, 24000)
            await store.save(self.conn, self.session, 2, "user", self.audio, 24000)
            self.assertEqual(list(self.root.iterdir()), [])
            self.assertTrue(
                await self.conn.fetchval(
                    "SELECT stored AND bucket=$1 AND expires_at BETWEEN now()+interval '30 days' - interval '1 minute' "
                    "AND now()+interval '30 days' FROM recordings",
                    bucket,
                )
            )
            await store.expire(self)  # Fresh audio makes no S3 requests.
            await self.expire_user()
            version_list = {
                "Versions": [
                    {"Key": key, "VersionId": "test-version"},
                    {"Key": key + ".other", "VersionId": "unrelated"},
                ]
            }
            s3.add_response("list_object_versions", version_list, listing)
            s3.add_client_error(
                "delete_object",
                "ServiceUnavailable",
                http_status_code=503,
                expected_params=deletion,
            )
            with self.assertLogs("jarvis", level="WARNING"):
                await store.expire(self)
            self.assertEqual(
                await self.conn.fetchval("SELECT count(*) FROM recordings"), 1
            )
            s3.add_response("list_object_versions", version_list, listing)
            s3.add_response("delete_object", {}, deletion)
            await store.expire(self)
            s3.assert_no_pending_responses()
        self.assertEqual(await self.conn.fetchval("SELECT count(*) FROM recordings"), 0)

    def test_fargate_requires_bucket(self):
        with (
            patch.dict(
                os.environ, {"AWS_EXECUTION_ENV": "AWS_ECS_FARGATE"}, clear=True
            ),
            self.assertRaisesRegex(ValueError, "JARVIS_RECORDINGS_BUCKET"),
        ):
            RecordingStore.from_env()
