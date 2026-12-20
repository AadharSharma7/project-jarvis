# Project Jarvis

Jarvis is a local voice assistant with a simulated Iron Man helmet. The browser console shows the conversation, selected model, helmet state and calculated AI costs. The Python backend runs Pipecat and records each turn in Postgres.

## Run locally

Start the Docker engine, then run the local launcher from this directory. It uses Docker Compose to build Jarvis and start the app, Postgres, and Phoenix together with tracing enabled.

```sh
./run-local.sh
```

Open [the voice console](http://localhost:8765). Select **simulator** and start a session. Type “turn on the lights”, then “helmet status”. Ask “what did I just say?” to check session context. Try “close my helmet” and click **Confirm close** within ten seconds. Opening the faceplate likewise requires **Confirm open**. A new turn or a disconnect clears the pending request.

The simulator uses a small set of text commands and synthesizes speech locally with eSpeak NG. Pressing **Talk** and then **Stop and send** tests microphone capture and spoken playback. It gives a fixed acknowledgement of microphone input. OpenAI mode provides speech recognition and open-ended conversation.

## Use live voice

Copy `.env.example` to `.env` and set `OPENAI_API_KEY` to a billing-enabled key with access to `gpt-realtime-2.1` and `gpt-transcribe`. Run `./run-local.sh` again to pick up the change. Choose the OpenAI profile in a new session. Grant microphone permission on localhost and press **Talk** once to record. Press **Stop and send** when you finish. With the button focused, Space or Enter also activates it. At 30 seconds the browser stops recording and sends the turn automatically. In live mode, the browser plays reply audio as the provider delivers it. The console shows the final transcript, tool state, and cost when the turn completes. You can speak again once playback finishes.

A live session sends audio, text and simulated tool results to OpenAI. The backend owns the key and keeps one provider connection per conversation. Each profile applies to a new session. Postgres stores its settings and instructions as a snapshot. The simulator and OpenAI are the two implemented adapters. Another provider requires a corresponding adapter.

## Data and costs

Compose creates a private Postgres service and separate persistent volumes for database records and WAV recordings. Each conversation starts with its own simulated helmet. Only the local backend can execute allowlisted actions. Offline text uses the fixed command list. In live mode the model interprets natural phrasing, such as “switch the eyes on”. The backend validates the tool and its arguments in both modes. Either faceplate direction requires a fresh, one-time confirmation from the console. The app has no firmware or motor connection.

The database records sessions, turns, transcripts, tool executions, profile settings, usage and recording metadata. Audio files live in the app container's `/app/.data/<session-id>/` directory on the recordings volume. Set `RECORDING_DAYS` in `.env` to change the 30-day default. Cleanup runs on startup and hourly while running. Transcript and cost records persist until explicitly removed. This local version requires no AWS account. S3 storage and a shared deployment are future work.

The browser shows each provider call in the current turn and a running **AI service cost in USD**. Each request gets a ledger entry, including transcription and model follow-ups after tool calls. Estimates apply saved rates to usage, with cached tokens counted once. Transcription uses provider duration when available and submitted audio duration otherwise. Unknown charges are flagged separately. Simulator sessions make zero provider calls. To inspect historical totals:

```sh
docker compose exec db psql -U jarvis -c 'SELECT * FROM session_costs;'
```

Open **Analytics** to see all-time estimated spend and browse ended sessions. Filter by mode, inclusive start dates in your browser’s time zone, or a full session ID or prefix, then select **Apply filters**. Open a conversation for its transcript, session cost, and expandable call costs per turn. The all-time total includes recorded calls from active sessions and stays independent of the history filters. Unknown charges are flagged wherever a total is shown.

Prices are seeded from the [Realtime model](https://developers.openai.com/api/docs/models/gpt-realtime-2.1) and [transcription model](https://developers.openai.com/api/docs/models/gpt-transcribe) documentation. Actual billed charges come from the provider's billing reports.

## Testing and operation

```sh
docker compose exec -T app python -m unittest discover -s tests -v
docker compose logs app
docker compose -f compose.yaml -f compose.tracing.yaml down
```

To diagnose a failed turn, run `docker compose logs --tail 100 --timestamps -f app`. A Jarvis error entry includes the turn ID, session ID, stage, and exception type. For example, `stage=provider_connect` identifies the WebSocket handshake, while `stage=provider_session_setup` covers configuring the established connection. Transcription, realtime generation, tool execution, recording, and reply delivery have their own stage labels. The traceback includes filenames, line numbers, functions, and chained exception types. Jarvis omits raw exception messages, source lines, and local variable values because they can contain credentials or conversation content.

Tests cover command intent and confirmation, cached usage accounting, a local OpenAI protocol double, and a simulator conversation against the running server and Postgres. The simulator test leaves a session with synthetic recordings for inspection. The protocol test rolls back its database transaction. For a live check, ask a spoken question, follow up with “turn on the lights”, then inspect the reply, state and individual charges in the console.

The service binds to loopback for a single trusted local user. Stopping Compose preserves the database, recordings, and trace volumes. See [the original design](Project_JARVIS.md) for the hardware and cloud roadmap.

## Trace a voice turn with Phoenix

The local launcher starts [Phoenix](http://localhost:6006), stores traces in a Docker volume, and configures the app to export traces in the background.

Open the [Jarvis console](http://localhost:8765), start an OpenAI session, press **Talk**, say “turn on the lights”, press **Stop and send**, and let the spoken reply finish. This uses your configured OpenAI account. In Phoenix, open **Projects → jarvis → Spans** and click the latest **Jarvis turn**. Allow a few seconds for batched export. The **Sessions** tab groups turns from the same conversation.

A spoken light command normally shows these spans in time order:

1. **transcription** covers submitting the audio and receiving the transcript.
2. **realtime** covers the model response requesting a tool.
3. **helmet tool** shows the tool name and the simulator outcome.
4. A second **realtime** covers the model's follow-up reply.
5. **browser.playback** records the browser's playing acknowledgement and ends when the browser reports completion, interruption, or playback failure.

The root events mark when the first provider audio becomes available and when Jarvis sends the first audio to the browser. On the **browser.playback** span, compare **jarvis.send_to_playback_ms** across turns. The browser measures from sending the turn to the first playback indication (the Web Audio output clock for streaming or the media element's playing event for a WAV). This estimates what the listener experiences. Physical speaker latency can vary. **jarvis.playback_mode** identifies streamed PCM or buffered WAV playback. The span timestamps reflect the server receiving the acknowledgements. A disconnected client or missing acknowledgement is marked explicitly. If the client stays connected without acknowledging playback, the trace closes after 210 seconds. Text input skips transcription. The offline simulator exercises tools and playback without model calls.

Trace attributes include the session and turn IDs, model, usage when available, and outcomes. Use the IDs to look up transcripts and usage in Postgres. Jarvis's cost ledger remains the source for calculated session costs.

### Inspect prompts, tools, and replies

Traces contain metadata by default. To capture conversation content in local Phoenix, set `JARVIS_TRACE_CONTENT=true` in your local `.env`, run `./run-local.sh`, and start a new conversation. In **Projects → jarvis → Spans**, open the new **Jarvis turn** and its child spans.

| Span | Content available when enabled |
|---|---|
| Jarvis turn | Typed input or user transcript, and Jarvis’s final reply |
| transcription | Transcript returned for voice input |
| realtime | System instructions, this turn’s user message, available tool definitions, and the model’s reply or requested tool calls. Follow-up calls include the tool results sent back to the model. |
| helmet tool | Executed tool name, JSON arguments, and returned simulator state and outcome |

The offline simulator shows its input, reply, and any executed tool. It uses a fixed acknowledgement for microphone input. The scripted OpenAI console below exercises the full set of fields locally.

Enabled traces persist conversation text and tool payloads in the Phoenix volume. Raw microphone audio, generated audio bytes, and connection credentials are excluded. To return to metadata-only tracing, set `JARVIS_TRACE_CONTENT=false` and rerun `./run-local.sh`. The setting applies to future traces. Previously exported spans retain their original contents.

### Reproduce the full trace without an API key

With the tracing stack running, launch the test console in a terminal:

```sh
docker compose -f compose.yaml -f compose.tracing.yaml run --rm -p 127.0.0.1:8766:8000 app uvicorn tests.trace_console:app --host 0.0.0.0 --port 8000
```

Open [localhost:8766](http://localhost:8766), select the OpenAI profile, start a session, press **Talk**, then press **Stop and send** after a moment. This console connects to a local scripted provider. Any audio input produces the test transcript “Could you switch the eyes on?”, a tool call, and a 1.2-second test tone delivered in twelve paced chunks. Wait for **Ready**, then inspect the resulting turn in Phoenix. Test ledger entries live in the separate Postgres schema `jarvis_trace_test`. Press Ctrl-C in the test console terminal when done.

To stop the tracing stack while retaining its data:

```sh
docker compose -f compose.yaml -f compose.tracing.yaml stop
```

The ordinary `docker compose up -d --wait` uses the base configuration with tracing disabled.
