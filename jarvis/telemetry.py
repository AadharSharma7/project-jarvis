"""Metadata spans with optional local conversation content. The browser acknowledges playback on the turn's own socket."""

import asyncio
import json
import os

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import StatusCode

tracer = trace.NoOpTracer()


def configure():
    global tracer
    endpoint = os.getenv("JARVIS_TRACE_ENDPOINT")
    if not endpoint:
        return None
    provider = TracerProvider(
        resource=Resource.create(
            {
                "service.name": "jarvis",
                "openinference.project.name": "jarvis",
            }
        )
    )
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, timeout=2))
    )
    tracer = provider.get_tracer("jarvis.turns")
    return provider


class TurnTrace:
    def __init__(self, session, tid, config):
        self.include_content = (
            os.getenv("JARVIS_TRACE_CONTENT", "").strip().lower() == "true"
        )
        self.attributes = {
            "session.id": str(session),
            "jarvis.turn.id": tid,
            "jarvis.provider": config["provider"],
            "jarvis.model": config["model"],
        }
        self.root = tracer.start_span(
            "Jarvis turn",
            context=Context(),
            attributes={**self.attributes, "openinference.span.kind": "CHAIN"},
        )
        self.context = trace.set_span_in_context(self.root, Context())
        self.call = None
        self.playback = None
        self.timer = None
        self.done = False

    def child(self, name, kind, **attrs):
        return tracer.start_span(
            name,
            context=self.context,
            attributes={**self.attributes, "openinference.span.kind": kind, **attrs},
        )

    def begin_call(self, model, stage):
        self.call = self.child(stage, "LLM", **{"llm.model_name": model})

    def realtime_inputs(self, messages, tools):
        for i, message in enumerate(messages):
            for key, value in message.items():
                self.call.set_attribute(f"llm.input_messages.{i}.message.{key}", value)
        for i, tool in enumerate(tools):
            self.call.set_attribute(f"llm.tools.{i}.tool.json_schema", json.dumps(tool))

    def realtime_outputs(self, items):
        messages = []
        for item in items:
            if item.get("type") == "function_call":
                message = {
                    "role": "assistant",
                    "tool_calls.0.tool_call.id": item["call_id"],
                    "tool_calls.0.tool_call.function.name": item["name"],
                    "tool_calls.0.tool_call.function.arguments": item["arguments"],
                }
            elif item.get("type") == "message":
                text = " ".join(
                    c.get("transcript") or c.get("text", "")
                    for c in item.get("content", [])
                )
                message = {"role": "assistant", "content": text}
            else:
                continue
            i = len(messages)
            for key, value in message.items():
                self.call.set_attribute(f"llm.output_messages.{i}.message.{key}", value)
            messages.append(message)
        return messages

    def finish_call(self, status, usage):
        if self.call is None:
            return
        for key, attr in (
            ("input_tokens", "prompt"),
            ("output_tokens", "completion"),
            ("total_tokens", "total"),
        ):
            count = (usage or {}).get(key)
            if isinstance(count, int):
                self.call.set_attribute("llm.token_count." + attr, count)
        self.call.set_attribute("jarvis.outcome", status)
        self.call.set_status(
            StatusCode.OK if status == "completed" else StatusCode.ERROR
        )
        self.call.end()
        self.call = None

    def sent_audio(self, mode="buffered"):
        self.attributes["jarvis.playback_mode"] = mode
        self.root.set_attribute("jarvis.playback_mode", mode)
        self.root.add_event("reply sent to browser")
        self.timer = asyncio.get_running_loop().call_later(
            210, self.end, "unacknowledged"
        )

    def browser(self, event, send_to_playback_ms=None):
        if (
            self.done
            or self.timer is None
            or event not in ("playing", "ended", "blocked", "error", "interrupted")
        ):
            return
        if self.playback is None:
            self.playback = self.child("browser.playback", "CHAIN")
        if event == "playing":
            if type(send_to_playback_ms) is int and 0 <= send_to_playback_ms <= 270000:
                self.playback.set_attribute(
                    "jarvis.send_to_playback_ms", send_to_playback_ms
                )
            self.playback.add_event("playing")
        else:
            self.end(event)

    def end(self, outcome):
        if self.done:
            return
        self.done = True
        if self.timer:
            self.timer.cancel()
        self.finish_call("interrupted", None)
        status = StatusCode.OK if outcome in ("ended", "no_audio") else StatusCode.ERROR
        if self.playback is not None:
            self.playback.set_attribute("jarvis.outcome", outcome)
            self.playback.set_status(status)
            self.playback.end()
        self.root.set_attribute("jarvis.outcome", outcome)
        self.root.set_status(status)
        self.root.end()
