"""Scripted Realtime protocol peer for local integration checks."""

import base64
import json
from uuid import uuid4


async def peer(ws):
    async def next_event(kind):
        e = json.loads(await ws.recv())
        assert e["type"] == kind, (e["type"], kind)
        return e

    async def emit(kind, **fields):
        await ws.send(json.dumps({"type": kind, **fields}))

    async def response(output, usage):
        await emit(
            "response.done",
            response={
                "id": str(uuid4()),
                "status": "completed",
                "usage": usage,
                "output": output,
            },
        )

    await next_event("session.update")
    await emit("session.updated")
    await next_event("input_audio_buffer.append")
    await next_event("input_audio_buffer.commit")
    await emit(
        "conversation.item.input_audio_transcription.completed",
        item_id=str(uuid4()),
        transcript="turn on the lights",
        usage={"seconds": 1},
    )
    await next_event("response.create")
    usage = {
        "input_token_details": {
            "text_tokens": 10,
            "audio_tokens": 20,
            "cached_tokens": 0,
        },
        "output_token_details": {"text_tokens": 2, "audio_tokens": 0},
        "total_tokens": 32,
    }
    await response(
        [
            {
                "type": "function_call",
                "call_id": "lights",
                "name": "set_lights",
                "arguments": '{"enabled":true}',
            }
        ],
        usage,
    )
    result = await next_event("conversation.item.create")
    assert json.loads(result["item"]["output"])["lights"] is True
    await next_event("response.create")
    await emit(
        "response.output_audio.delta",
        delta=base64.b64encode(bytes(4800)).decode(),
    )
    await response(
        [{"type": "message", "content": [{"transcript": "Lights are on."}]}],
        None,
    )
