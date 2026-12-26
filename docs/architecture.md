# NIVO architecture

## Session lifecycle

Run a single API worker on the machine holding the simulation files. The dashboard sends authenticated control requests and polls run metadata. The Python simulator on the API host scans one-second windows locally. Idle samples stay on that host. A simulation ID exists during idle and is distinct from the session ID. The browser never opens an ingestion socket.

The default detector measures the fraction of non-DC spectral power between 14 and 19 Hz. The generated 15 Hz cue and the device simulator's 18 Hz cue both qualify. A trained detector compares the normalized spectrum with the user's NIVO centroid and competing labels. Wake calls the same session creation service as POST /api/v1/sessions and opens one authenticated WebSocket. The independent CLI demo contacts the API only after detecting its cue.

The 20-second simulation uses 5 seconds of idle, 3 seconds of wake, then 4 seconds each of SEARCH, NEXT and CANCEL. Detection at second 6 leaves 140 packets at the default batch size. A run without a cue finishes without a session.

## Transport and inference

- Send a bearer header on either /ws/v1/ingest/{id} or /ws/v1/session/{id}. Wait for LISTENING. Send JSON data in time-major order or samples in channel-major order. Use 250 Hz, up to one second per frame, and a consistent channel count.
- The server assembles one-second windows. It reports per-channel fractions within the simulator amplitude range and gives flat channels zero quality. These are diagnostic heuristics.
- The baseline scores each signature against total 4–45 Hz power. The trained classifier uses cosine similarity against normalized spectral centroids. A confident negative or wake match suppresses action. Uncertain matches use the baseline. A sustained command fires once until released or changed. Buffers, confidence and application state belong to one session.
- Each packet receives telemetry, an intent result or a recoverable error. Optional seq starts at zero. A reconnect acknowledges the next expected sequence. The Python clients retry three times with increasing delay. The server retains abnormal disconnects for 15 seconds. Send {"type":"end"} for immediate durable closure. Normal socket close, inactivity and abandoned startup also expire sessions.
- Control tasks and sockets are process-local. Run status lasts one hour. Historical sessions remain available by ID after restart. An abrupt crash can leave the last saved state unfinished. Start a new session to resume acquisition.

## Calibration and training

Sign in before uploading to reuse a model across visits. The dashboard accepts a JSON array of trial objects. Each has a label and samples containing six arrays of 250 finite numbers. The optional sampling_rate must equal 250. Record several independent NIVO trials, negative activities such as REST, READING, THINKING, BLINK, EYE_MOVEMENT, MOVEMENT or ARTIFACT, and optional intent examples. Use the same device and channel ordering during inference.

For a synthetic dashboard practice file, run this from the repository root in the backend environment.

```bash
python - <<'PY'
import json
from pathlib import Path
import numpy as np
data = np.load("data/mock_signals/example.npy")
trials = [{"label": label, "samples": data[t*250:(t+1)*250].T.tolist()}
          for label, start in [("REST",0),("NIVO",5),("SEARCH",8),("NEXT",12),("CANCEL",16)]
          for t in range(start,start+3)]
Path("practice.json").write_text(json.dumps(trials))
PY
```

For the API, POST /api/v1/calibration/start with {"trials":15}. Use the returned calibration_id in POST /api/v1/calibration/{id}/trials once per object. POST /api/v1/calibration/complete with {"calibration_id":"…"} to train. POST /api/v1/models/train with the same payload retrains and creates a new version. GET /api/v1/models lists newest first. New dashboard runs and sessions use the latest model for the authenticated account. The standalone local demo uses its baseline unless a model is passed to LocalBioEngine.

Training requires NIVO and a negative class. Leave-one-out accuracy excludes singleton classes and is null if no trial is eligible. Practice data demonstrates wiring only. Reusing the simulation artifact for both fitting and playback cannot establish real-world performance.

## Actions and AI

The context engine pairs the recognized intent with the application's input. LangGraph routes ASK_AI to the provider and other intents to a session-local README viewer. SEARCH filters lines by substring, NEXT and BACK cycle through matches, SELECT records the highlighted line, and CANCEL resets the viewer. Results appear in the action log. CANCEL clears the application action. Stream termination is separate.

The default mock works offline. For an installed Ollama model set NIVO_AI_PROVIDER=ollama, NIVO_OLLAMA_MODEL to its name and NIVO_OLLAMA_URL to the server origin. Restart the API. Compose defaults to host.docker.internal for Ollama. The provider checks model availability after wake and sends only the app prompt to /api/generate on ASK_AI. Provider failure returns an error action. The default artifact exercises navigation. To exercise ASK_AI, send a 28 Hz simulation window in an authenticated session with a task in the session creation body.

## Storage and access

SQLAlchemy Core applies revision 001 on startup or via python -m backend.app.storage. Native development defaults to SQLite. Compose uses a persistent PostgreSQL volume unless NIVO_DATABASE_URL overrides it. Database selection does not transfer existing data. Back up the database and NIVO_DATA_DIR together.

Users, hashed expiring tokens, devices, sessions, calibration metadata, models, model versions, intent events and AI requests are durable. Prompts and action results are stored. Live raw packets are transient. Explicitly uploaded calibration arrays remain in .nivo-data on the API host. Restrict access and remove datasets when no longer needed. Deleting those files prevents retraining.

Registration and login use username and password. Passwords use Argon2. Bearer tokens expire after 24 hours and logout revokes the presented token. Development demo access creates a separate temporary identity each time. Health, API docs and account creation/login are public. Set ENVIRONMENT=production to disable guest access and mock hardware. Use TLS, restricted registration, rate limiting and a managed database before exposing the service beyond local development.
