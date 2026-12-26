NIVO — Current State vs. Build Spec: Complete Gap Analysis
What's Actually Built (Working)
Signal processing pipeline (filter, artifact clipping, bandpass)

Feature extractor (band power, RMS, quality score)

Baseline intent classifier (FFT frequency-bucket approach)

Confidence layer (threshold + cooldown + consistency)

Wake detector (alpha/beta band power scoring)

Session state machine (all 6 states, valid transitions enforced)

Session manager

Context engine (basic structured output)

Mock AI provider + AI agent (action mapping)

Hardware abstraction base class (BioSignalDevice ABC)

SimulationAdapter + OpenBCIAdapter stub

Signal ingestion normalizer (sample-major ↔ channel-major)

FastAPI backend with all core REST endpoints + WebSocket

local_bio_engine.py (wake → session → WebSocket → intent demo)

Basic React dashboard (start/stop, logs, intent display)

Docker Compose (API + dashboard)

OpenBCI CSV converter script

5 backend tests (pipeline, wake, intent, confidence, session states)

.env.example, pytest.ini, requirements.txt

Gaps — Broken or Missing Right Now
1. mock_hardware_streamer.py doesn't exist
The test file imports from simulator.mock_hardware_streamer import generate_artifact and the README documents python3 -m simulator.mock_hardware_streamer --session .... The file is completely absent from simulator/. This means pytest currently fails on import, and the dashboard-owned simulation path in main.py that instantiates MockHardwareStreamer is broken.

2. Two-stage wake architecture is not wired up
The build spec (and 3build.md) is explicit: the dashboard button should only start a local idle loop, and the WebSocket should only open after the wake cue is detected internally. Right now main.py skips this entirely — pressing "Start simulator" immediately creates a session and opens a WebSocket. The local idle → wake → connect flow described in the spec doesn't exist in the dashboard path.

3. No database layer at all
build.md section 23 requires PostgreSQL with tables for users, devices, sessions, models, model_versions, calibration_sessions, intent_events, and AI_requests. The .env.example has NIVO_DATABASE_URL=sqlite:///./nivo.db but there is zero ORM, zero migrations, zero DB models anywhere. Everything is in-memory only — a server restart wipes all sessions and intents.

4. No real authentication
POST /api/v1/auth/demo returns a hardcoded "demo-token" string. There is no token validation, no middleware, no protected routes. The spec requires a proper auth layer.

5. Calibration system is a stub
The calibration endpoints exist (/calibration/start, /calibration/complete) but they only store a dict in memory. There is no trial recording, no signal collection during calibration, no dataset saving, no per-user model training, and no association of a calibration result to the wake detector or classifier. The spec dedicates an entire section (section 9) to this.

6. No ML training pipeline
build.md section 27 defines a ml/ directory with training, evaluation, and model management. None of it exists. The classifier is permanently a hardcoded FFT frequency-bucket lookup — there's no path to train a real model from calibration data, no model versioning beyond a string label, and no POST /api/v1/models/train that actually does anything.

7. AI gateway is a mock with no real provider
MockProvider returns a hardcoded string. The spec requires a real AIProvider abstraction with OpenAI, Gemini, or local LLM implementations behind it, switchable via NIVO_AI_PROVIDER env var. The config already has the ai_provider field but nothing reads it to select a real provider.

8. AI agent has no tool execution
The agent maps intents to action strings but never actually executes anything. SEARCH doesn't search, ASK_AI doesn't call an LLM, SELECT doesn't interact with any application. The spec requires real tool/action execution per intent.

9. LangGraph integration is planned but absent
3build.md explicitly calls for LangGraph as the orchestration layer for intent dockets. There's no LangGraph dependency, no graph definition, no node/edge structure.

10. Frontend is a single-file minimal console, not the full dashboard
The spec (section 21) requires: live WebSocket connection status, signal quality per channel, wake confidence display, intent confidence display, AI provider status, session duration, latency, and AI response display. The current UI shows state, session ID, packet count, signal quality (one number), last intent, and a log. Missing: per-channel status, wake confidence, AI response rendering, session duration timer, WebSocket connected/disconnected indicator.

11. No docs/ directory or architecture documentation
The spec requires architecture docs as a deliverable. Nothing exists beyond the README and the build MD files.

12. config.py has a channel mismatch
settings.channels = 4 but the simulator, mock signals, and OpenBCI converter all use 6 channels. This is a silent inconsistency that will cause shape mismatches depending on which path is used.

13. No reconnect / error recovery in the WebSocket path
The spec (section 20) requires reconnect handling. The --loop flag is documented in the README for the streamer, but since the streamer doesn't exist, this is unimplemented. The local_bio_engine has no retry logic either.

14. Test coverage is thin
The spec (section 29) lists ~15 test categories. Currently there are 4 tests covering the happy path only. Missing: WebSocket connection test, AI gateway test, context construction test, session termination test, error recovery test, end-to-end integration test (wake → WebSocket → intent → agent → close).

15. generate_system_test_wave.py exists but example.npy may be stale
The script in scripts/ generates the correct multi-intent sequence (idle → wake → SEARCH → NEXT → CANCEL). It's unclear if the current example.npy was generated from this script or from the old flat alpha recording that caused the CANCEL flood described in 3build.md.

Priority Order to Close the Gaps
Priority	Gap	Why
1	Create mock_hardware_streamer.py	Breaks tests and the entire dashboard simulation path right now
2	Wire two-stage wake flow in dashboard	Core architectural requirement, currently bypassed
3	Database layer (SQLite → Postgres)	Sessions, calibration, and intents are lost on restart
4	Real calibration pipeline	Without it, the classifier never improves beyond the hardcoded FFT
5	Real AI provider (OpenAI/Gemini)	MockProvider makes the AI gateway meaningless
6	ML training pipeline	Needed to graduate from frequency-bucket to a real model
7	LangGraph orchestration	Planned integration, needed for multi-step agent actions
8	Full dashboard UI	Signal quality per channel, wake confidence, AI response
9	Auth middleware	All routes are currently unprotected
10	Docs + test coverage	Required deliverable, currently sparse
