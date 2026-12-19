# Project JARVIS — Iron Man Helmet

**Project goal:** Build a wearable Iron Man helmet connected to a conversational AI agent hosted on AWS. Use an ESP32-S3 as the helmet's local controller and an iPhone hotspot for internet connectivity. Start with a minimal voice assistant that controls lights and a motorized faceplate; expand to a reusable platform for future devices.

**Design status:** Proposed implementation plan, not a tested hardware design. Exact servo selection, pin assignments, wiring, power requirements and firmware depend on the chosen helmet and development board.

## 1. Scope and milestones

| Capability | MVP | Future |
|---|---|---|
| Spoken AI conversation | Yes | More natural, interruptible speech |
| Open / close faceplate | Yes | Improved mechanism and diagnostics |
| LED eye lights on / off | Yes | Brightness and effects |
| Physical buttons, manual release, motor cutoff | Yes | Improved ergonomics |
| Phone hotspot / home Wi-Fi | Yes | Dedicated cellular option |
| Local operation without internet | Physical controls only | Offline voice commands |
| Cloud memory | Session context only | Persistent personal memory |
| Camera, visual reasoning | No | Yes |
| Wake word | Optional after MVP | Yes |
| HUD, AR, head tracking | No | Optional |
| Mobile/web dashboard | No | Yes |
| Raspberry Pi | No | Only if justified by edge computing |

### MVP acceptance criteria

- Press the talk button once to record a question, press it again to send, and hear a coherent response through the helmet speaker.
- Continue a multi-turn conversation in a single session.
- Say “turn on the lights,” “turn off the lights,” “open my helmet” or “close my helmet”; receive the actual outcome, not a fabricated confirmation.
- Closing requires an explicit current request, local physical confirmation and working safety interlocks. No automatic closure on startup or reconnect.
- Physical controls and emergency release remain usable without Wi-Fi or AWS.
- Demonstrate recovery from lost connectivity, duplicate commands and a backend restart without unexpected movement.
- No camera, AR, local LLM, dashboard or Raspberry Pi is required.

## 2. Architecture

```mermaid
flowchart TD
    U[User] --> M[I2S microphone / talk button]
    M --> E[ESP32-S3 with PSRAM]
    E <-->|Wi-Fi| H[iPhone hotspot]
    H <-->|Internet / TLS WebSocket| A[AWS ALB]
    A <--> F[ECS Fargate: Python FastAPI JARVIS]
    F <-->|Audio / tool events| L[Cloud conversational AI API]
    E --> S[I2S amplifier and speaker]
    E --> D[Local deterministic hardware controller]
    D --> LED[LED driver]
    D --> MOT[Servo power / motor controller]
    B[Physical buttons / limit and obstruction sensors] --> D
    K[Independent physical motor power cutoff] --> MOT
```

### Responsibilities

- **ESP32-S3:** Wi-Fi, TLS, microphone capture, audio playback, connection recovery, command validation, hardware state machine, buttons and safety monitoring. Use separate firmware tasks for networking/audio and hardware control; do not block the hardware task on cloud responses.
- **iPhone:** Supplies internet through Personal Hotspot; does not need a custom app. Home Wi-Fi is useful for development. A 2.4 GHz-compatible hotspot configuration is needed for typical ESP32-S3 boards; on iPhone, try Maximize Compatibility if association fails.
- **AWS:** Hosts the reusable Python agent, session management, authenticated device connection and tool routing. It does not directly control GPIO or bypass local safety checks.
- **AI provider:** Speech recognition, reasoning, tool selection and speech generation. For MVP use a turn-based pipeline; later consider a realtime speech-to-speech API.
- **Raspberry Pi:** Not required. Add later if Linux/Python at the edge, advanced video or offline inference becomes necessary. If embedded audio proves too difficult, a Pi is a reasonable fallback.

## 3. Technology choices

| Layer | MVP choice |
|---|---|
| Device | ESP32-S3 development board with PSRAM |
| Firmware | C/C++ with ESP-IDF (Arduino/PlatformIO also possible for early LED tests) |
| Device transport | Secure WebSocket (WSS), JSON control frames, binary audio frames |
| Backend | Python 3, FastAPI, asyncio, Uvicorn |
| AI | Cloud transcription + tool-capable LLM + TTS |
| Conversation state | In-memory per authenticated session, bounded history |
| Hosting | Docker, ECR, ECS Fargate, Application Load Balancer |
| Credentials | AWS Secrets Manager, per-device credentials |
| Logs | CloudWatch, structured logs without raw audio by default |
| Tests | pytest, simulated WebSocket device, firmware bench tests |
| Infrastructure | Terraform or AWS CDK, after manual deployment works |

Do not introduce Redis, DynamoDB, MQTT, API Gateway, S3 or multiple microservices for the first working demo unless needed. A single Fargate task is sufficient for MVP; it is not highly available.

## 4. Hardware bill of materials

Approximate USD planning ranges, not current verified quotes or a compatibility-checked shopping cart.

| Part | Quantity | Estimate | Notes |
|---|---:|---:|---|
| ESP32-S3 board with PSRAM | 1 | $12–30 | Verify usable GPIO, PSRAM and audio interfaces |
| I2S digital microphone | 1 | $5–15 | Select a compatible breakout |
| I2S class-D amplifier + matched speaker | 1 | $10–25 | Low-volume testing; match impedance and ratings |
| LEDs, diffusers, resistors, driver | 1 set | $10–25 | Keep light out of eyes and preserve visibility |
| Push buttons, switches, sensors | 1 set | $20–50 | Talk, light, faceplate, limit/obstruction sensing, cutoff |
| Servos and mounting linkages | As required | $20–60 | Match torque, voltage and design; purchase after shell choice |
| Regulated supplies, fuse, protected battery pack | 1 set | $35–85 | Size for motor peak current and board/audio load |
| Breadboard, wires, connectors, multimeter | 1 set | $25–50 | Start with bench prototype |
| Helmet shell / printed kit | 1 | $80–200 | Choose documented motorized design |
| Paint, padding, fasteners | 1 set | $25–60 | Ventilation and quick removal |
| **Total hardware** | | **$242–600** | Excludes printer, shipping and tax |

First purchase: board, microphone, amplifier/speaker, LEDs, resistors, breadboard and buttons. Delay servo and battery purchases until requirements are known. Start with a certified USB bench supply; never test a newly assembled powered mechanism while wearing it.

### Power and mechanical safety

Use separate appropriately regulated logic/audio and motor power branches, with grounding as required by the selected driver and design. Do not power motors from GPIO. Size wiring, regulator and fuse using actual datasheets and measured peak/stall current; do not guess. Use a protected commercially manufactured battery pack and keep power/heat-producing parts away from the head. A motor cutoff must physically interrupt motor power independently of software. A mechanical quick release must work even with dead electronics. Limit switches alone do not detect pinching; design obstruction detection, mechanical clearances and force limiting, and test them on a fixture. Never treat the helmet as protective equipment or use it where impaired vision/hearing is hazardous. If a safe mechanism cannot be demonstrated, retain manual faceplate operation.

## 5. Repository layout

```text
project-jarvis/
  README.md
  docs/
    architecture.md
    protocol.md
    hardware.md
    safety.md
  backend/
    app/
      main.py             # FastAPI WebSocket / health endpoints
      auth.py
      sessions.py
      protocol.py
      agent.py
      audio.py
      tools.py
      device_gateway.py
      config.py
    tests/
    requirements.txt
    Dockerfile
    .env.example
  firmware/
    CMakeLists.txt
    main/
      main.cpp
      wifi.cpp
      transport.cpp
      audio.cpp
      hardware.cpp
      safety.cpp
      protocol.cpp
  simulator/
    device.py
  helmet/
    design-notes.md
    wiring.md
  infrastructure/
  .gitignore
```

Keep secrets, Wi-Fi passwords, recordings and device private credentials out of Git. The layout is a proposed structure, not a generated runnable codebase.

## 6. Device protocol

Use one authenticated WSS connection per helmet. The talk button uses the same two presses as the browser. The first press starts recording, and the second stops recording and sends the turn. At 30 seconds the device stops and sends automatically. Use distinct short tones for the start and end of capture so the wearer can tell when the microphone is listening. Keep the microphone off while waiting for and playing the reply. Discard unfinished audio on disconnect. Opening or closing the faceplate requires a separate local confirmation for that direction.

Proposed audio format: mono PCM signed 16-bit little-endian, 16 kHz for input, in 20 ms chunks (640 bytes each). Agree on output format separately (e.g. PCM16 at 24 kHz) and resample where necessary. Confirm actual formats supported by the chosen provider and audio driver. Buffer bounded amounts of audio; stop cleanly on disconnect. Use JSON text messages for metadata and binary WebSocket messages for audio. One active utterance per device initially; audio frames belong to the active turn.

```json
{"type":"hello","protocol_version":1,"device_id":"helmet-001"}
{"type":"audio_start","turn_id":"t-001","sample_rate":16000,"format":"pcm_s16le"}
{"type":"audio_end","turn_id":"t-001"}
{"type":"command","command_id":"c-001","action":"set_lights","args":{"enabled":true},"expires_in_ms":3000}
{"type":"command_result","command_id":"c-001","status":"completed","state":{"lights":true}}
{"type":"response_audio_start","turn_id":"t-001","sample_rate":24000,"format":"pcm_s16le"}
{"type":"response_audio_end","turn_id":"t-001"}
```

Also support `state_report`, `error`, `ping`/`pong` (or WebSocket heartbeat), `cancel`, and `command_result` statuses `accepted`, `completed`, `rejected`, `failed`, `expired`. For faceplate movement, acceptance is not completion. Verify final position with sensors. Track IDs, reject duplicates/replays, discard pending commands on reconnect and never retry motor actions blindly. Use a fresh connection/session nonce and monotonic local deadlines, with server-issued expiry and synchronized time or an equivalent freshness handshake. A relative TTL alone cannot detect a command delayed before reception. Set bounded timeouts for operations; exact values require testing.

## 7. AI agent and tools

Start with a simple agent, not a multi-agent system. Use provider-native function calling or PydanticAI behind a small adapter. Keep the tool implementations independent of the model provider.

| Tool | Arguments | Result |
|---|---|---|
| `set_lights` | `enabled: bool` | Confirmed light state or error |
| `open_helmet` | none | Completion or rejection |
| `close_helmet` | none | Requires local confirmation; completion or rejection |
| `get_helmet_status` | none | Current device-reported state |

Example system prompt:

```text
You are JARVIS, a concise, calm personal AI assistant.
Have normal conversations and use authorized tools when the user explicitly requests a device action.
Never invent hardware results. Report the actual command outcome.
Do not infer permission to move the faceplate from unrelated conversation.
Never bypass safety controls. Do not close the faceplate automatically.
If the device is offline, explain that hardware control is unavailable.
```

Backend workflow:

1. Authenticate device, associate it with the owner and create a session.
2. Collect a bounded utterance, then transcribe it.
3. Pass transcript and recent conversation to the model with tool schemas.
4. Validate tool arguments and authorization outside the model. Require explicit current intent for movement.
5. Send an allowlisted command to the connected device and await a matching result with a timeout. The WebSocket receive loop must continue processing acknowledgments while agent work runs separately.
6. Return tool result to the model for final wording; do not claim success on timeout.
7. Generate speech and send it back as binary audio chunks.
8. Clear turn buffers, retain bounded session history and return to standby.

Example: “JARVIS, turn on the lights.” → transcription → `set_lights(true)` → device applies LED output → acknowledgment → “Lights are on, sir.”

## 8. Firmware design

Use distinct tasks/modules: Wi-Fi/reconnect, WebSocket, audio capture/playback, hardware state machine and safety monitoring. Queues transfer messages between tasks. Hardware state is owned by a single controller task, not arbitrary network handlers.

Faceplate states: `UNKNOWN`, `OPEN`, `CLOSED`, `OPENING`, `CLOSING`, `FAULT`, `EMERGENCY_STOP`. Boot with motor output disabled. If position is unknown or sensors disagree, refuse cloud motion until locally inspected/reset. Opening/closing requires healthy sensors, valid fresh command, no fault, no emergency stop and a safe physical mechanism. For closing, require deliberate local confirmation (prefer hold-to-run). Stop on obstruction, limit violation, sensor failure, timeout, emergency cutoff or loss of command authorization/connection during motion. No autonomous restart after fault. Test limits and force/obstruction detection independently of Wi-Fi.

Illustrative pseudocode (not firmware ready to flash):

```text
on_command(command):
    reject if invalid, expired, duplicate or unauthorized
    if action == SET_LIGHTS:
        set LED driver; report output state
    else if action is OPEN or CLOSE:
        reject unless local safety conditions are healthy
        if CLOSE: require local deliberate confirmation
        begin bounded motion under hardware state machine

hardware_tick():
    if emergency_stop or fault or obstruction or motion_timeout:
        disable motor power/output; latch fault; report failure
    else if moving and target_limit_verified:
        stop motor; update position; report completed
```

Physical button events use the same safety state machine, except emergency cutoff is electrically independent. Use a separate local watchdog and fail-safe motor-enable circuit appropriate to the hardware; software watchdogs alone are not a substitute for safe mechanics.

## 9. Implementation order — MVP

### Step 1 — Text chatbot (day 1)
- Create repository and Python environment.
- Set API credentials using environment variables; add `.env` to `.gitignore`.
- Build a terminal chatbot with session history and JARVIS personality.
- Add fake hardware tools and test success/failure responses.
- Exit criterion: multi-turn text conversation plus simulated lights and faceplate commands.

### Step 2 — Local voice bot (days 2–4)
- Use laptop microphone and speakers; press once to record and again to send, with automatic send at 30 seconds.
- Transcribe → model → synthesize speech.
- Handle silence, API errors and turn timeout.
- Exit criterion: spoken conversations and simulated commands work end to end.

### Step 3 — FastAPI gateway and simulator (days 4–6)
- Implement `/healthz` and `/ws/device`; validate device token at handshake.
- Create Python simulated device to send audio, accept commands and acknowledge results.
- Separate receive loop from agent task; use one serialized sender and bounded queues.
- Test duplicate commands, disconnection and timeouts.
- Exit criterion: backend and simulator complete a conversation without hardware.

### Step 4 — ESP32 basics (week 2)
- Install ESP-IDF and verify board-specific configuration and PSRAM.
- Flash a blink example; add a button and LED driver.
- Connect to home Wi-Fi and then iPhone hotspot.
- Connect to local backend using development network configuration; use proper TLS in deployed testing.
- Exit criterion: authenticated device connection and voice/text-triggered LED commands with acknowledgments.

### Step 5 — ESP32 audio (weeks 2–3)
- Bench-test I2S microphone capture and playback independently.
- Verify sample rate, channel selection, bit alignment and gain.
- Send short captured recordings to backend; then play returned audio.
- Add the talk button with press-to-start and press-to-send behavior, bounded buffers, timeouts and reconnect behavior.
- Exit criterion: actual ESP32 microphone → backend → speaker conversation. This is the main technical risk; prove it before shell assembly.

### Step 6 — Deploy backend (week 3)
- Package backend in Docker; test locally.
- Deploy one Fargate service behind an HTTPS ALB; configure WSS endpoint.
- Set credentials, logs, health checks and a budget alarm.
- Test from iPhone hotspot away from home network.
- Exit criterion: voice and light control through cloud endpoint; no laptop needed.

### Step 7 — Faceplate bench prototype (weeks 3–5)
- Choose documented helmet mechanism and scale to fit.
- Determine servo specifications and safe power supply from design and datasheets.
- Assemble mechanism on a fixture, with independent cutoff and manual release.
- Add position/obstruction sensing and deterministic motion controller.
- Verify repeated operations and every fault test before integration.
- Exit criterion: safe, confirmed motion on bench. If not proven, do not motorize a worn helmet.

### Step 8 — Assemble helmet (weeks 5–7)
- Dry-fit shell, finish paint and install padding/ventilation.
- Mount microphone, speaker, lights and switches; protect wiring.
- Use removable enclosure for power and controller if needed.
- Check manual removal, visibility, audio volume and temperature.
- Exit criterion: complete MVP demo with safe physical controls and tested cloud AI.

### Step 9 — Document and release (week 8)
- Record demo video, architecture, build instructions, costs, test results and known limitations.
- Add CI for backend tests and firmware compilation where feasible.
- Publish repository without secrets, private recordings or licensed STL files you cannot redistribute.

Timeline is illustrative (~4–8+ weeks part-time), not a guarantee; mechanical work and embedded audio may take longer.

## 10. AWS deployment details

```text
Helmet → iPhone hotspot → HTTPS/WSS ALB → Fargate task → AI API
                                             ├─ Secrets Manager
                                             └─ CloudWatch Logs
```

1. Create ECR repository and push Docker image (target task CPU architecture).
2. Create ECS cluster/task definition and service. Start with 0.25–0.5 vCPU and 0.5–1 GB RAM as allowed by Fargate; load-test and resize. Choose region near user/provider.
3. Configure public ALB HTTPS listener with ACM certificate and DNS name, target group for container port, and `/healthz` health checks. ALB supports WebSocket upgrade; use heartbeat shorter than configured idle timeout.
4. Place tasks in private subnets with outbound access via NAT or another approved egress design for external AI calls. For a lower-cost prototype, public-IP tasks in public subnets can be used with inbound security group allowing only the ALB and no direct public inbound; understand trade-offs. Use least-privilege task execution and application roles.
5. Inject API secret/device token through Secrets Manager; never expose provider key to firmware. Rotate device credentials; validate TLS certificate and hostname, do not disable verification.
6. Configure CloudWatch log retention and AWS Budgets alert. Set deployment health checks and graceful shutdown to invalidate active sessions/commands.
7. Device reconnects with backoff and jitter; it reports state rather than replaying stale operations. ALB connection is pinned to a target while open; reconnection can hit a different task.
8. For multiple tasks later, use shared session state and device routing/message broker; an in-memory WebSocket registry cannot route across tasks without additional infrastructure.

MVP cost planning: reserve roughly $30–80/month for a small always-on task plus ALB and basic logging/public IPv4 costs, potentially substantially more with NAT gateways, traffic and AI usage. This is an unverified budget placeholder, not a quote. Check the AWS Pricing Calculator for selected region, networking and hours. AI API costs are separate; set limits for audio duration, concurrency and usage. For early development use a local backend; delete unused cloud resources after experiments, including ALB, NAT, public IPs and retained storage/logs as appropriate.

## 11. Testing checklist

- [ ] Unit tests: tool allowlist, invalid arguments, unauthorized actions, session isolation.
- [ ] Simulator: normal conversation, tool result correlation, delayed/duplicate result, disconnect, API timeout.
- [ ] Device: microphone and speaker independently, then complete voice turn, volume and intelligibility.
- [ ] Networking: home Wi-Fi, phone hotspot, wrong password, loss and recovery, expired credential, invalid TLS certificate.
- [ ] Hardware: lights, buttons, limit sensors, obstruction test on fixture, mechanical release, independent cutoff, power loss and brownout.
- [ ] Faults: disconnect mid-motion, backend restart, firmware watchdog reset, duplicate/expired movement commands, stuck sensor, no uncommanded movement after restart.
- [ ] Power/thermal: peak current, regulator headroom, temperature under representative load, battery runtime, safe shutdown.
- [ ] Privacy: no unintended audio capture; recording indicator and explicit microphone activation; no raw audio in logs; document provider processing.
- [ ] End-to-end: user speaks, model selects correct tool, actual operation verified, voice confirms outcome.

Measure turn latency (speech end to first playback), command round-trip, success/failure rate, reconnection time, memory/buffer use and battery runtime. Start with a few dozen repeatable bench tests; record actual measurements rather than claiming targets were achieved. A conversational target of roughly 2–5 seconds per turn is a starting objective, not a guarantee.

## 12. Full project roadmap after MVP

| Phase | Features | Architecture changes |
|---|---|---|
| V1.1 | Wake word, voice activity detection, streaming and interruption | Local wake word if feasible; realtime audio API; echo handling |
| V1.2 | Persistent memory, calendar, email, weather | DynamoDB or PostgreSQL; OAuth; scoped tools and explicit approvals for consequential actions |
| V1.3 | Camera and on-demand visual questions | Compatible camera board; JPEG upload; multimodal model; capture indicator and consent/privacy controls |
| V1.4 | Battery/temp telemetry, dashboard, device management | MQTT/AWS IoT Core optional; authenticated UI, device registry, metrics and signed OTA firmware |
| V2 | Offline voice commands, advanced vision, HUD | Consider Raspberry Pi or other edge computer; keep motor safety local; validate optical safety |
| V3 | Multiple superhero devices | Shared JARVIS API, per-device capabilities, owner permissions, state routing, distributed sessions |

For realtime speech, evaluate provider-supported audio formats and tool events. Keep the backend in the loop for authorization. For multiple devices, enforce per-device identities, capability-scoped tools and device selection; never let a prompt arbitrarily select an unauthorized device. For cameras, use on-demand capture rather than continuous recording by default. HUD is optional and must not compromise vision. For offline mode, basic buttons already work; local wake word/limited commands are a later feature, not full offline AI.

## 13. Portfolio deliverables

- Public GitHub repository with reproducible software setup, architecture and documented hardware configuration.
- Short demo: conversation, lights, faceplate on fixture or safe completed build, hotspot disconnect and manual fallback.
- Engineering write-up: why ESP32-S3 over Pi, device/cloud split, protocol, security, failure modes, latency and cost trade-offs.
- Actual test results, design limitations and measurements.
- Example future resume bullet (edit to match what was actually achieved): “Built a cloud-connected wearable AI assistant using ESP32-S3, Python/FastAPI and AWS ECS, integrating bidirectional audio, LLM tool calling and fault-aware device control over secure WebSockets.”

## 14. Start today

1. Create `project-jarvis` Git repository.
2. Build a Python text chatbot with fake `open_helmet`, `close_helmet`, `set_lights` tools.
3. Add laptop microphone and speech output.
4. Build a FastAPI WebSocket server and Python device simulator.
5. Order only the initial ESP32-S3/audio/LED bench components.
6. Prove cloud-connected audio and light control before purchasing the final mechanism or printing the shell.

## 15. Reference documentation

These are starting reference locations; verify current API and board-specific requirements before implementation.

- ESP-IDF: https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/
- FastAPI WebSockets: https://fastapi.tiangolo.com/advanced/websockets/
- OpenAI developer documentation: https://platform.openai.com/docs/
- PydanticAI: https://ai.pydantic.dev/
- AWS ECS: https://docs.aws.amazon.com/AmazonECS/latest/developerguide/Welcome.html
- AWS pricing calculator: https://calculator.aws/
- Helmet designs: https://www.printables.com/ and https://www.thingiverse.com/ (check license, fit and mechanism documentation).

**Final design decision:** Start with ESP32-S3 + phone hotspot + AWS, without Raspberry Pi. Build the software and audio path first. Use physical safety controls from the beginning. Expand only after the MVP is reliable.
