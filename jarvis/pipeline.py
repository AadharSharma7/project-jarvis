import asyncio
import json
import time

from pipecat.frames.frames import EndFrame, InputAudioRawFrame, TextFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.workers.runner import WorkerRunner

from .helmet import ACTIONS


class Turn(FrameProcessor):
    def __init__(self, conn, turn_id, provider, helmet, *, send_chunk=None):
        super().__init__()
        self.conn = conn
        self.turn_id = turn_id
        self.send_chunk = send_chunk
        self.provider = provider
        self.helmet = helmet
        self.stage = "pipeline"
        self.started = time.monotonic()
        self.first_audio_ms = None
        self.trace = None
        self.result = None
        self.error = None

    def first_audio(self):
        if self.first_audio_ms is None:
            if self.trace:
                self.trace.root.add_event("first provider audio available")
            self.first_audio_ms = round(1000 * (time.monotonic() - self.started))

    async def tool(self, action, args, *, call_id=None):
        self.stage = "tool_execution"
        span = (
            self.trace.child(
                "helmet tool",
                "TOOL",
                **{"tool.name": action if action in ACTIONS else "unknown"},
            )
            if self.trace
            else None
        )
        try:
            result = self.helmet.run(action, args)
            if span:
                span.set_attribute("jarvis.outcome", result["status"])
                if self.trace.include_content:
                    span.set_attributes(
                        {
                            "input.value": json.dumps(args),
                            "input.mime_type": "application/json",
                            "output.value": json.dumps(result),
                            "output.mime_type": "application/json",
                        }
                    )
                    if call_id is not None:
                        span.set_attribute("tool.call_id", call_id)
            await self.log_tool(action, args, result)
            return result
        finally:
            if span:
                span.end()

    async def log_tool(self, action, args, result):
        await self.conn.execute(
            """INSERT INTO tool_executions(turn_id,action,arguments,result)
                                 VALUES ($1,$2,$3,$4)""",
            self.turn_id,
            action,
            json.dumps(args),
            json.dumps(result),
        )

    async def begin_call(self, model, stage, rates):
        self.stage = stage
        if self.trace:
            self.trace.begin_call(model, stage)
        return await self.conn.fetchval(
            """INSERT INTO model_calls(turn_id,provider,model,stage,rates)
              VALUES ($1,'openai',$2,$3,$4) RETURNING id""",
            self.turn_id,
            model,
            stage,
            json.dumps(rates),
        )

    async def finish_call(self, call, rid, usage, cost, status):
        if self.trace:
            self.trace.finish_call(status, usage)
        await self.conn.execute(
            """UPDATE model_calls SET response_id=$2, usage=$3, calculated_usd=$4,
                 status=$5, ended_at=now() WHERE id=$1""",
            call,
            rid,
            json.dumps(usage),
            cost,
            status,
        )

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, (InputAudioRawFrame, TextFrame)):
            try:
                async with asyncio.timeout(60):
                    self.result = await self.provider.reply(
                        self, getattr(frame, "text", ""), getattr(frame, "audio", b"")
                    )
                self.first_audio()
            except Exception as exc:  # noqa: BLE001 - propagate adapter failures to the session owner
                self.error = exc
        else:
            await self.push_frame(frame, direction)

    async def run_turn(self, text, audio):
        worker = PipelineWorker(
            Pipeline([self]), idle_timeout_secs=None, enable_rtvi=False
        )
        runner = WorkerRunner(handle_sigint=False)
        await runner.add_workers(worker)
        frame = InputAudioRawFrame(audio, 24000, 1) if audio else TextFrame(text)
        await worker.queue_frames([frame, EndFrame()])
        await runner.run()
        if self.error:
            raise self.error
        return self.result
