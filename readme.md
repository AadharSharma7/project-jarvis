# Project Jarvis

Jarvis is a local voice assistant with a simulated Iron Man helmet. The browser console shows the conversation, selected model, helmet state and calculated AI costs. The Python backend runs Pipecat and records each turn in Postgres.

## Planned AWS voice flow

```mermaid
flowchart TD
    browser["Browser console"] <-->|"HTTPS console and WSS audio"| alb["Application Load Balancer"]
    alb -.->|"Sign in before opening the voice connection"| cognito["Amazon Cognito"]
    alb <-->|"Voice WebSocket"| jarvis["Jarvis on Fargate<br/>Verifies the owner's identity"]
    jarvis <-->|"Live audio and tool calls"| openai["OpenAI Realtime"]
    jarvis -->|"Transcripts and costs"| db[("RDS PostgreSQL")]
    jarvis -->|"User and reply recordings"| s3[("S3 · WAV files")]
```

## Run locally

Start the Docker engine, then run the local launcher from this directory. It uses Docker Compose to build Jarvis and start the app, Postgres, and Phoenix together with tracing enabled.

```sh
./run-local.sh
```

Open [the voice console](http://localhost:8765). Select **simulator** and start a session. Type “turn on the lights”, then “helmet status”. Ask “what did I just say?” to check session context. Try “close my helmet” and click **Confirm close** within ten seconds. Opening the faceplate likewise requires **Confirm open**. A new turn or a disconnect clears the pending request.

The simulator uses a small set of text commands and synthesizes speech locally with eSpeak NG. Pressing **Talk** and then **Stop and send** tests microphone capture and spoken playback. It gives a fixed acknowledgement of microphone input. OpenAI mode provides speech recognition and open-ended conversation.

The console uses `ws://` on HTTP and `wss://` on HTTPS. For local development, leave the hosted settings below blank and keep the default loopback port binding. Anyone with access to that local console is trusted.

The [temporary Fargate environment](infra/terraform/README.md) documents local Terraform validation, future deployment, and teardown with retained recordings and a final RDS snapshot.

## Database migrations and RDS connections

Compose runs a one-shot `migrate` service after Postgres becomes healthy and before the web app starts. Its successful exit is expected. The release command is `python -m jarvis.migrate`. It applies the numbered SQL files in `jarvis/migrations/` transactionally and records each applied version in `jarvis_migrations`. Repeating the command on the same database is safe. The first run also upgrades an existing Compose database in place. Web workers check the migration ledger and refuse to serve with pending migrations.

For RDS, use the database endpoint hostname in `DATABASE_URL` and mount the current AWS RDS CA bundle read-only in the container. Set `JARVIS_DB_CA_FILE` to its path for **both the migration job and the web task**. Both verify the certificate chain and the database hostname. Hosted mode requires the CA file. Compose's private local Postgres works with the existing defaults. At release time, run the migration command once against the intended database before starting the new workers. [Amazon RDS PostgreSQL TLS](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/PostgreSQL.Concepts.General.SSL.html)

Jarvis holds a Postgres session-level advisory lock on the dedicated connection for each active conversation. When another worker starts, it can recover abandoned sessions whose database connections have gone away. Active sessions keep their turns, cost records, and WebSockets on the original worker. If that worker stops, its WebSocket disconnects. Legacy open sessions created before ownership tracking are left untouched because their owner cannot be verified. Connect directly to Postgres or use session pooling for this lock to span the conversation.

Only `GET /healthz` accepts the task-IP Host header used by ALB target checks. It checks the database and returns a small readiness response. The console, Analytics and WebSocket still enforce their host and identity checks.

## Hosted browser sign-in

The hosted console uses Cognito managed login through an AWS Application Load Balancer (ALB). Signing in once covers the console, Analytics, and the voice WebSocket. Jarvis verifies the ALB-signed identity and requires the configured owner's Cognito subject on every protected HTTP request and WebSocket handshake. The backend also checks the WebSocket origin. An existing connection expires at the signed credential's expiration or after one hour, whichever comes first. **Sign out** closes the current tab’s socket, clears the ALB session cookies, and redirects to Cognito logout.

Set these server-side values together for hosted mode. A partial configuration prevents startup. The IDs below refer to your own AWS resources.

| Setting | Value |
|---|---|
| `JARVIS_PUBLIC_ORIGIN` | Exact HTTPS console origin, such as `https://jarvis.example.com`, including any nonstandard port |
| `JARVIS_ALB_ARN` | Full application load balancer ARN in a commercial AWS region |
| `JARVIS_COGNITO_ISSUER` | Exact issuer for your user pool, usually `https://cognito-idp.<region>.amazonaws.com/<pool-id>` |
| `JARVIS_COGNITO_CLIENT_ID` | App client ID used by the ALB’s Cognito action |
| `JARVIS_OWNER_SUB` | Your user's immutable **sub** attribute in that user pool |
| `JARVIS_COGNITO_DOMAIN` | Cognito managed login hostname, without a scheme or path |

For the future AWS deployment, disable self-registration and provision the owner's account. The HTTPS listener must authenticate with Cognito before forwarding browser traffic, including `/api/*` and `/ws/*`. Use the default ALB cookie name, preserve the browser-facing Host header, and restrict incoming task traffic to the ALB. Register `<public-origin>/oauth2/idpresponse` as the app client's callback and `<public-origin>/signed-out` as an allowed sign-out URL. Serve that exact signed-out path as a public fixed response at the ALB. The app's internal `GET /healthz` probe needs no identity. Allow the app to fetch verification keys over HTTPS from the AWS ALB key endpoint in the signer's region. [AWS ALB authentication](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/listener-authenticate-users.html)

To exercise hosted access locally, run `docker compose exec -T app python -m unittest tests.test_owner_auth -v` with the ordinary local stack running. This starts a temporary app with test identities, a local signing key and real HTTP/WebSocket connections. No Cognito pool or AWS credentials are needed.

## Use live voice

Copy `.env.example` to `.env` and set `OPENAI_API_KEY` to a billing-enabled key with access to `gpt-realtime-2.1` and `gpt-transcribe`. Run `./run-local.sh` again to pick up the change. Choose the OpenAI profile in a new session. Grant microphone permission on localhost and press **Talk** once to record. Press **Stop and send** when you finish. With the button focused, Space or Enter also activates it. At 30 seconds the browser stops recording and sends the turn automatically. In live mode, the browser plays reply audio as the provider delivers it. The console shows the final transcript, tool state, and cost when the turn completes. You can speak again once playback finishes.

A live session sends audio, text and simulated tool results to OpenAI. The backend owns the key and keeps one provider connection per conversation. Each profile applies to a new session. Postgres stores its settings and instructions as a snapshot. The simulator and OpenAI are the two implemented adapters. Another provider requires a corresponding adapter.

## Data and costs

Compose creates a private Postgres service and separate persistent volumes for database records and WAV recordings. Each conversation starts with its own simulated helmet. Only the local backend can execute allowlisted actions. Offline text uses the fixed command list. In live mode the model interprets natural phrasing, such as “switch the eyes on”. The backend validates the tool and its arguments in both modes. Either faceplate direction requires a fresh, one-time confirmation from the console. The app has no firmware or motor connection.

### Recording storage and retention

The backend's runtime selects the recording store for both user audio and Jarvis replies. The simulator and live profiles follow the same rule.

| Where Jarvis runs | Where it saves WAV files |
|---|---|
| Docker Compose on your laptop | The Docker `recordings` volume under `/app/.data/<session-id>/<turn>-<speaker>.wav`. This uses no AWS credentials. |
| ECS Fargate | `s3://<bucket>/recordings/<session-id>/<turn>-<speaker>.wav`. Set `JARVIS_RECORDINGS_BUCKET` on the task. Jarvis detects Fargate from the ECS-provided `AWS_EXECUTION_ENV=AWS_ECS_FARGATE` and refuses to start if the bucket is missing. |

**Retention defaults to 30 days** in both environments. Postgres tracks each recording’s location and expiry. Jarvis checks for expired audio at startup and hourly, including after downtime. It removes the metadata after the file or S3 object has been deleted. S3 cleanup removes all versions and delete markers for that exact recording key. Failed deletions are retried. Transcripts, session history and costs have separate lifetimes. The existing `RECORDING_DAYS` setting controls the retention assigned to new recordings.

For a future Fargate deployment, supply a private general-purpose S3 bucket in the task’s region with Block Public Access enabled. The task role needs `s3:PutObject`, `s3:DeleteObject`, and `s3:DeleteObjectVersion` for `recordings/*`, and `s3:ListBucketVersions` on the bucket scoped to that prefix. Use the task role credential chain. Configure an S3 Lifecycle expiration rule for `recordings/` at 30 days so expiry continues when Jarvis is offline. On a versioned bucket, include noncurrent-version expiration and expired delete marker cleanup as well. S3 processes lifecycle expiration asynchronously. Keep the lifecycle rule aligned if you change `RECORDING_DAYS`. [AWS S3 expiration behavior](https://docs.aws.amazon.com/AmazonS3/latest/userguide/lifecycle-expire-general-considerations.html)

Run `docker compose exec -T app python -m unittest tests.test_recordings -v` to test local writes, S3 requests, expiry and retry with synthetic WAV data and a local S3 SDK test double.

### Usage and costs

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

The suite includes a two-worker test using an isolated database schema and a local Realtime provider double. To repeat the certificate checks, run `./tests/test-db-tls.sh` from the host with the local Compose stack running and OpenSSL installed. It creates a disposable TLS-enabled Postgres server on an isolated Docker network, runs the migration, verifies the app pool uses TLS, checks invalid certificates, and removes the test resources.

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
docker compose exec -T app python -m tests.trace_console
docker compose -f compose.yaml -f compose.tracing.yaml run --rm -p 127.0.0.1:8766:8000 app uvicorn tests.trace_console:app --host 0.0.0.0 --port 8000
```

Open [localhost:8766](http://localhost:8766), select the OpenAI profile, start a session, press **Talk**, then press **Stop and send** after a moment. This console connects to a local scripted provider. Any audio input produces the test transcript “Could you switch the eyes on?”, a tool call, and a 1.2-second test tone delivered in twelve paced chunks. Wait for **Ready**, then inspect the resulting turn in Phoenix. Test ledger entries live in the separate Postgres schema `jarvis_trace_test`. Press Ctrl-C in the test console terminal when done.

To stop the tracing stack while retaining its data:

```sh
docker compose -f compose.yaml -f compose.tracing.yaml stop
```

The ordinary `docker compose up -d --wait` uses the base configuration with tracing disabled.
