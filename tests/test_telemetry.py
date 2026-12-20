import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from websockets.asyncio.server import serve

from jarvis.helmet import Helmet
from jarvis.pipeline import Turn
from jarvis.providers import PROMPT, TOOLS, Realtime
from jarvis.telemetry import TurnTrace
from tests.realtime_peer import peer


class PlaybackTrace(unittest.IsolatedAsyncioTestCase):
    async def test_browser_acknowledgements_and_abandoned_turns(self):
        provider = TracerProvider()
        sink = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(sink))
        with patch("jarvis.telemetry.tracer", provider.get_tracer("test")):
            for outcome in ("ended", "blocked", "interrupted", "disconnected"):
                turn = TurnTrace(
                    "local-session", 1, {"provider": "local", "model": "simulator"}
                )
                turn.sent_audio()
                turn.browser("playing", 123)
                if outcome == "disconnected":
                    turn.end(outcome)
                else:
                    turn.browser(outcome)
                turn.browser("ended")
                spans = sink.get_finished_spans()
                self.assertEqual(
                    [s.name for s in spans], ["browser.playback", "Jarvis turn"]
                )
                self.assertEqual(spans[0].attributes["jarvis.send_to_playback_ms"], 123)
                self.assertEqual(spans[0].parent.span_id, spans[1].context.span_id)
                self.assertTrue(
                    all(s.attributes["jarvis.outcome"] == outcome for s in spans)
                )
                sink.clear()
        provider.shutdown()


class ContentTrace(unittest.IsolatedAsyncioTestCase):
    async def test_scripted_voice_turn_with_and_without_content(self):
        provider = TracerProvider()
        self.addCleanup(provider.shutdown)
        sink = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(sink))
        cfg = {
            "provider": "openai",
            "model": "scripted",
            "transcription": "test-stt",
            "voice": "test",
        }
        async with asyncio.timeout(20), serve(peer, "127.0.0.1", 0) as server:
            endpoint = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            for enabled in (False, True):
                with (
                    self.subTest(enabled=enabled),
                    patch.dict(os.environ, OPENAI_API_KEY="local-test-only"),
                    patch("jarvis.telemetry.tracer", provider.get_tracer("test")),
                ):
                    if enabled:
                        os.environ["JARVIS_TRACE_CONTENT"] = "true"
                    else:
                        os.environ.pop("JARVIS_TRACE_CONTENT", None)
                    adapter = Realtime(cfg, endpoint=endpoint)
                    try:
                        turn = Turn(AsyncMock(), 1, adapter, Helmet())
                        turn.trace = TurnTrace("test", 1, cfg)
                        user, reply, _, _ = await turn.run_turn("", bytes(48000))
                        turn.trace.end("ended")
                    finally:
                        await adapter.close()
                    spans = sink.get_finished_spans()
                    sink.clear()
                    if not enabled:
                        for span in spans:
                            self.assertFalse(
                                any(
                                    key.startswith(
                                        (
                                            "input.",
                                            "output.",
                                            "llm.input_messages",
                                            "llm.output_messages",
                                            "llm.tools",
                                        )
                                    )
                                    for key in span.attributes
                                )
                            )
                        continue
                    stt, first, tool, followup, root = [
                        span.attributes for span in spans
                    ]
                    self.assertEqual(stt["output.value"], user)
                    self.assertEqual(root["input.value"], user)
                    self.assertEqual(
                        first["llm.input_messages.0.message.content"], PROMPT
                    )
                    self.assertEqual(
                        first["llm.input_messages.1.message.content"], user
                    )
                    self.assertEqual(
                        [
                            json.loads(first[f"llm.tools.{i}.tool.json_schema"])
                            for i in range(len(TOOLS))
                        ],
                        TOOLS,
                    )
                    key = "llm.output_messages.0.message.tool_calls.0.tool_call."
                    self.assertEqual(first[key + "function.name"], "set_lights")
                    self.assertEqual(first[key + "id"], tool["tool.call_id"])
                    self.assertEqual(
                        json.loads(first[key + "function.arguments"]),
                        json.loads(tool["input.value"]),
                    )
                    self.assertTrue(json.loads(tool["output.value"])["lights"])
                    self.assertEqual(
                        followup["llm.input_messages.3.message.content"],
                        tool["output.value"],
                    )
                    self.assertEqual(
                        followup["llm.output_messages.0.message.content"], reply
                    )
