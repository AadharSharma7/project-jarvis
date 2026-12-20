"""Scripted Realtime protocol peer for local integration checks."""

import asyncio
import base64
import json
from uuid import uuid4


async def peer(
    ws,
    *,
    transcript="Could you switch the eyes on?",
    action="set_lights",
    args=None,
    outcome="completed",
    reply="Lights are on.",
    chunks=(bytes(4800),),
    chunk_interval=0,
):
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
        transcript=transcript,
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
                "name": action,
                "arguments": json.dumps({"enabled": True} if args is None else args),
            }
        ],
        usage,
    )
    result = await next_event("conversation.item.create")
    state = json.loads(result["item"]["output"])
    assert state["status"] == outcome
    if action == "set_lights":
        assert state["lights"] is True
    await next_event("response.create")
    for chunk in chunks:
        await emit(
            "response.output_audio.delta", delta=base64.b64encode(chunk).decode()
        )
        if chunk_interval:
            await asyncio.sleep(chunk_interval)
    await response(
        [{"type": "message", "content": [{"transcript": reply}]}],
        None,
    )
