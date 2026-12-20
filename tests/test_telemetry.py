import unittest
from unittest.mock import patch

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from jarvis.telemetry import TurnTrace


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
