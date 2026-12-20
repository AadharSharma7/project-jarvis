"""Turn adapters for the Pipecat pipeline. A Realtime connection spans all turns."""

import asyncio
import base64
import io
import json
import os
import wave
from decimal import Decimal
from urllib.parse import urlencode

from websockets.asyncio.client import connect

from .helmet import ACTIONS, intent
from .ledger import RATES, price

PROMPT = """You are Jarvis, a concise conversational voice assistant for a simulated helmet.
Speak naturally with a subtle southern British accent by default.
Use tools only for an explicit current request. Report only the returned
device outcome. Understand natural phrasing such as "switch the eyes off". For status
questions read the state; for hypothetical or ambiguous requests, explain or ask for
clarification. Both opening and closing require the user to confirm the specific
movement in the console. A pending request means the faceplate has not moved.
Read current status if asked about the result. Never invent state."""

TOOLS = [
    {
        "type": "function",
        "name": name,
        "description": name.replace("_", " "),
        "parameters": {
            "type": "object",
            "properties": {"enabled": {"type": "boolean"}}
            if name == "set_lights"
            else {},
            "required": ["enabled"] if name == "set_lights" else [],
            "additionalProperties": False,
        },
    }
    for name in ACTIONS
]


class Demo:
    def __init__(self):
        self.previous = ""

    async def reply(self, turn, text, pcm):
        if pcm:
            text = "[Recorded audio • simulator has no speech recognition]"
            answer = "Microphone received. For helmet commands in simulator mode, type a command below."
        else:
            action, args = intent(text)
            if action:
                result = await turn.tool(action, args)
                if result["status"] == "confirmation_required":
                    direction = "open" if action == "open_helmet" else "close"
                    answer = f"Confirm {direction} in the console within ten seconds."
                else:
                    lights = "on" if result["lights"] else "off"
                    answer = f"The simulated faceplate is {result['faceplate']}. The lights are {lights}."
            elif text.lower().strip(" ?.") == "what did i just say" and self.previous:
                answer = f'You said, "{self.previous}".'
            else:
                answer = "Simulator ready. Try turn on the lights, open my helmet, or helmet status."
        self.previous = text
        turn.stage = "speech_synthesis"
        proc = await asyncio.create_subprocess_exec(
            "espeak-ng", "--stdout", "--", answer, stdout=asyncio.subprocess.PIPE
        )
        raw, _ = await proc.communicate()
        with wave.open(io.BytesIO(raw), "rb") as f:
            audio, rate = f.readframes(f.getnframes()), f.getframerate()
        return text, answer, audio, rate

    async def close(self):
        pass


class Realtime:
    def __init__(self, config, *, endpoint="wss://api.openai.com/v1/realtime"):
        self.config = config
        self.endpoint = endpoint
        self.ws = None

    async def send(self, event):
        await self.ws.send(json.dumps(event))

    async def event(self):
        event = json.loads(await self.ws.recv())
        if event["type"] == "error":
            raise RuntimeError("Provider rejected a realtime event")
        return event

    async def start(self, turn=None):
        if self.ws:
            return
        cfg = self.config
        if turn is not None:
            turn.stage = "provider_connect"
        self.ws = await connect(
            self.endpoint + "?" + urlencode({"model": cfg["model"]}),
            additional_headers={
                "Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]
            },
            open_timeout=10,
        )
        if turn is not None:
            turn.stage = "provider_session_setup"
        await self.send(
            {
                "type": "session.update",
                "session": {
                    "type": "realtime",
                    "instructions": PROMPT,
                    "tools": TOOLS,
                    "max_output_tokens": 768,
                    "audio": {
                        "input": {
                            "turn_detection": None,
                            "transcription": {"model": cfg["transcription"]},
                        },
                        "output": {"voice": cfg["voice"]},
                    },
                },
            }
        )
        while (await self.event())["type"] != "session.updated":
            pass

    async def reply(self, turn, text, pcm):
        content_trace = (
            turn.trace if turn.trace and turn.trace.include_content else None
        )
        await self.start(turn)
        if pcm:
            model = self.config["transcription"]
            rate = {"usd_per_minute": "0.0045"} if model == "gpt-transcribe" else {}
            stt = await turn.begin_call(model, "transcription", rate)
            await self.send(
                {
                    "type": "input_audio_buffer.append",
                    "audio": base64.b64encode(pcm).decode(),
                }
            )
            await self.send({"type": "input_audio_buffer.commit"})
            while True:
                e = await self.event()
                if e["type"].endswith("input_audio_transcription.failed"):
                    raise RuntimeError("Transcription failed")
                if e["type"].endswith("input_audio_transcription.completed"):
                    text = e["transcript"]
                    if content_trace:
                        content_trace.root.set_attribute("input.value", text)
                        content_trace.call.set_attribute("output.value", text)
                    usage = e.get("usage") or {}
                    seconds = usage.get("seconds", len(pcm) / 48000)
                    cost = (
                        Decimal(str(seconds)) * Decimal(rate["usd_per_minute"]) / 60
                        if rate
                        else None
                    )
                    await turn.finish_call(
                        stt,
                        e["item_id"],
                        usage or {"submitted_seconds": seconds},
                        cost,
                        "completed",
                    )
                    break
        else:
            turn.stage = "submit_text"
            await self.send(
                {
                    "type": "conversation.item.create",
                    "item": {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": text}],
                    },
                }
            )
        audio = bytearray()
        reply = []
        model = self.config["model"]
        handled = {}
        if content_trace:
            messages = [
                {"role": "system", "content": PROMPT},
                {"role": "user", "content": text},
            ]
        for _ in range(5):
            call = await turn.begin_call(model, "realtime", RATES.get(model, {}))
            if content_trace:
                content_trace.realtime_inputs(messages, TOOLS)
            await self.send({"type": "response.create"})
            while True:
                e = await self.event()
                if e["type"] == "response.output_audio.delta":
                    chunk = base64.b64decode(e["delta"], validate=True)
                    if not chunk:
                        continue
                    if len(chunk) % 2 or len(audio) + len(chunk) > 8_640_000:
                        raise RuntimeError("Invalid response audio size")
                    first = not audio
                    turn.first_audio()
                    audio.extend(chunk)
                    if turn.send_chunk:
                        turn.stage = "stream_reply"
                        await turn.send_chunk(turn, chunk, first)
                        turn.stage = "realtime"
                elif e["type"] == "response.done":
                    break
            response = e["response"]
            if content_trace:
                messages.extend(
                    content_trace.realtime_outputs(response.get("output", []))
                )
            usage = response.get("usage")
            await turn.finish_call(
                call, response["id"], usage, price(model, usage), response["status"]
            )
            if response["status"] != "completed":
                raise RuntimeError("Incomplete provider response")
            needs_reply = False
            for item in response.get("output", []):
                if item["type"] == "function_call":
                    turn.stage = "tool_execution"
                    call_id = item["call_id"]
                    if call_id not in handled:
                        args = json.loads(item["arguments"])
                        handled[call_id] = await turn.tool(
                            item["name"], args, call_id=call_id
                        )
                    turn.stage = "submit_tool_result"
                    await self.send(
                        {
                            "type": "conversation.item.create",
                            "item": {
                                "type": "function_call_output",
                                "call_id": call_id,
                                "output": json.dumps(handled[call_id]),
                            },
                        }
                    )
                    if content_trace:
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call_id,
                                "content": json.dumps(handled[call_id]),
                            }
                        )
                    needs_reply = True
                else:
                    reply.extend(
                        c.get("transcript") or c.get("text", "")
                        for c in item.get("content", [])
                    )
            if not needs_reply:
                return text, " ".join(reply), bytes(audio), 24000
        raise RuntimeError("Tool round limit exceeded")

    async def close(self):
        if self.ws:
            await self.ws.close()
