# Project Jarvis

Jarvis is a local, push-to-talk voice assistant with a simulated Iron Man helmet. The browser console shows the conversation, selected model, helmet state and calculated AI costs. The Python backend runs Pipecat and records each turn in Postgres.

## Run locally

Install Docker with Compose, start the Docker engine, then run from this directory:

```sh
docker compose up --build --wait -d
```

Open [the voice console](http://localhost:8765). Select **simulator** and start a session. Type “turn on the lights”, then “helmet status”. Ask “what did I just say?” to check session context. Try “close my helmet” and confirm the simulated closure within ten seconds. A new turn or a disconnect clears the pending request.

The simulator uses a small set of text commands and synthesizes speech locally with eSpeak NG. Holding the talk button tests microphone capture and spoken playback. It gives a fixed acknowledgement of microphone input. OpenAI mode provides speech recognition and open-ended conversation.

## Use live voice

Copy `.env.example` to `.env` and set `OPENAI_API_KEY` to a billing-enabled key with access to `gpt-realtime-2.1` and `gpt-transcribe`. Run `docker compose up -d --wait` to pick up the change. Choose the OpenAI profile in a new session. Grant microphone permission on localhost and hold the talk button while speaking. Release to submit. The focused button also supports holding Space or Enter. Audio is limited to 30 seconds per turn. Replies play after the model finishes the turn.

A live session sends audio, text and simulated tool results to OpenAI. The backend owns the key and keeps one provider connection per conversation. Each profile applies to a new session. Postgres stores its settings and instructions as a snapshot. The simulator and OpenAI are the two implemented adapters. Another provider requires a corresponding adapter.

## Data and costs

Compose creates a private Postgres service and separate persistent volumes for database records and WAV recordings. Each conversation starts with its own simulated helmet. Only the local backend can execute allowlisted actions. Opening or closing requires a matching current utterance. Closing additionally requires the simulator confirmation button. The app has no firmware or motor connection.

The database records sessions, turns, transcripts, tool executions, profile settings, usage and recording metadata. Audio files live in the app container's `/app/.data/<session-id>/` directory on the recordings volume. Set `RECORDING_DAYS` in `.env` to change the 30-day default. Cleanup runs on startup and hourly while running. Transcript and cost records persist until explicitly removed. This local version requires no AWS account. S3 storage and a shared deployment are future work.

The browser shows each provider call in the current turn and a running **AI service cost in USD**. Each request gets a ledger entry, including transcription and model follow-ups after tool calls. Estimates apply saved rates to usage, with cached tokens counted once. Transcription uses provider duration when available and submitted audio duration otherwise. Unknown charges are flagged separately. Simulator sessions make zero provider calls. To inspect historical totals:

```sh
docker compose exec db psql -U jarvis -c 'SELECT * FROM session_costs;'
```

Prices are seeded from the [Realtime model](https://developers.openai.com/api/docs/models/gpt-realtime-2.1) and [transcription model](https://developers.openai.com/api/docs/models/gpt-transcribe) documentation. Actual billed charges come from the provider's billing reports.

## Testing and operation

```sh
docker compose exec -T app python -m unittest discover -s tests -v
docker compose logs app
docker compose down
```

Tests cover command intent and confirmation, cached usage accounting, a local OpenAI protocol double, and a simulator conversation against the running server and Postgres. The simulator test leaves a session with synthetic recordings for inspection. The protocol test rolls back its database transaction. For a live check, ask a spoken question, follow up with “turn on the lights”, then inspect the reply, state and individual charges in the console.

The service binds to loopback for a single trusted local user. Stopping Compose preserves both volumes. See [the original design](Project_JARVIS.md) for the hardware and cloud roadmap.
