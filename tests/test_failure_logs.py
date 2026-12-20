import json
import os
import unittest
from unittest.mock import AsyncMock, patch

from jarvis.app import conversation

CANARY = "sk-local-diagnostic-canary"


class TurnFailureLogs(unittest.IsolatedAsyncioTestCase):
    async def check_failure(self, stage, connect, *, audio=False):
        socket = AsyncMock()
        socket.query_params = {}
        message = {"type": "websocket.receive"}
        if audio:
            message["bytes"] = bytes(4800)
        else:
            message["text"] = json.dumps({"text": "a private test transcript"})
        socket.receive.side_effect = [message, {"type": "websocket.disconnect"}]
        db = AsyncMock()
        db.fetchval.return_value = 17
        config = {
            "provider": "openai",
            "model": "test",
            "voice": "test",
            "transcription": "test",
        }
        with (
            patch.dict(os.environ, OPENAI_API_KEY=CANARY),
            patch("jarvis.providers.connect", connect),
            patch("jarvis.app.storage.store.save", new_callable=AsyncMock),
            self.assertLogs("jarvis", level="ERROR") as logs,
        ):
            await conversation(socket, db, "local-test-session", config)
        output = "\n".join(logs.output)
        self.assertIn("Turn 17 failed", output)
        self.assertIn(f"stage={stage} session=local-test-session", output)
        self.assertIn("Traceback (most recent call last):", output)
        self.assertRegex(output, r'providers\.py", line \d+, in ')
        self.assertNotIn(CANARY, output)
        self.assertNotIn("Authorization:", output)
        self.assertNotIn("a private test transcript", output)
        self.assertEqual(socket.send_json.call_args.args[0]["type"], "error")
        self.assertNotIn(CANARY, str(socket.send_json.call_args))
        return output

    async def test_handshake_timeout_with_secret_in_cause_and_notes(self):
        async def fail_connect(*args, **kwargs):
            try:
                raise OSError("Authorization: Bearer " + CANARY)
            except OSError as cause:
                exc = TimeoutError(CANARY)
                exc.add_note(CANARY)
                raise exc from cause

        output = await self.check_failure("provider_connect", fail_connect)
        self.assertIn("in fail_connect", output)
        self.assertIn("OSError", output)
        self.assertIn("TimeoutError", output)

    async def test_later_failures_have_their_own_stage(self):
        for stage, events, audio in (
            ("provider_session_setup", [], False),
            ("transcription", ["session.updated"], True),
            ("realtime", ["session.updated"], False),
        ):
            with self.subTest(stage=stage):
                peer = AsyncMock()
                peer.recv.side_effect = [json.dumps({"type": e}) for e in events] + [
                    RuntimeError(CANARY)
                ]
                await self.check_failure(
                    stage, AsyncMock(return_value=peer), audio=audio
                )
