# Working on Jarvis

Read readme.md for the current local workflow. Project_JARVIS.md describes the longer-term helmet design.

The browser sends bounded, mono PCM16 at 24 kHz over a same-origin WebSocket. FastAPI owns each conversation, Pipecat processes turns, and the provider adapter owns model-specific events. Keep model credentials server-side. Keep audio and private configuration outside Git.

Hosted browser routes require the configured owner's ALB-signed Cognito identity, including Analytics, static assets and WebSocket upgrades. Keep the existing origin check alongside authentication. Local development uses the loopback-only Compose binding.

Postgres holds profile snapshots, tool results and call-level usage. Preserve the rates used for historical calculations. Missing usage leaves the charge unknown. Count each provider response once. Update the session aggregate and its tests when adding another billing unit.

Put schema changes in a new numbered SQL migration. Run them with `python -m jarvis.migrate` before worker startup. Keep hosted database TLS verification and session ownership checks in place when changing connection or recovery code.

Keep Compose recordings in the local volume and Fargate recordings in the configured S3 bucket. Preserve the 30-day default for both and retain the expiry record until the audio is removed.

Keep helmet operations in the simulator. Use intent() for offline text. In live mode the model interprets the current request, and the backend validates the tool and arguments. Either faceplate direction needs fresh action-specific local confirmation, which expires on timeout, a subsequent turn or disconnect. A future physical controller must independently validate all motion and report its actual outcome.

Run `docker compose up --build -d --wait` and `docker compose exec -T app python -m unittest discover -s tests -v` before reporting changes to the conversation path. Use the local provider double for routine tests. State explicitly when a paid provider has been tested.
