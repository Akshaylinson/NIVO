# NIVO

Privacy-first, simulator-first BioSignal-to-Intent-to-AI reference implementation. It classifies deliberately calibrated interaction patterns; it does **not** read arbitrary thoughts.

See [architecture, calibration and provider setup](docs/architecture.md).

## Run

Use `docker compose up --build` for PostgreSQL, API and dashboard. For native development use Python 3.12+ and Node 22. Run the API and frontend in separate terminals from the repository root. Native development uses SQLite. Export settings from .env.example as needed.


```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
.venv/bin/uvicorn backend.app.main:app --reload
cd frontend && npm install && npm run dev
```

Open `http://localhost:5173`; API docs are at `http://localhost:8000/docs`. Run backend checks with `.venv/bin/pytest backend/tests -q`.

The architecture keeps wake detection local (see `wake_detection/`). A WebSocket at `/ws/v1/session/{id}` exists only for active sessions. The built-in simulator has deterministic test signatures for NIVO and the six supported intents; replace it with a hardware adapter without changing downstream interfaces. With the API running, `python3 -m simulator.local_bio_engine` performs the specified wake → WebSocket → SEARCH → agent → close demo.

## Dashboard simulation

Choose **Start simulator** for the two-stage simulation. A local scan detects the NIVO cue before session creation. The simulation then searches this README, advances to the next match and cancels. Register before calibration to keep access to your models. You can also run a temporary demo without an account.

Regenerate the default file with `python scripts/generate_system_test_wave.py`. The OpenBCI importer below overwrites it.

## Simulation injection architecture

The development data path is intentionally equivalent to a future hardware path:

```text
Static mock artifact (.npy / JSON matrix)
  → Python MockHardwareStreamer
  → FastAPI /ws/v1/ingest/{session_id}
  → normalize public packet to channel × time samples
  → processing → features → intent → structured AI gateway request
```

`data/mock_signals/` is reserved for small, pre-processed public artifacts.
Files must contain a two-dimensional `time × channel` float matrix.  The
directory is suitable for 10–20 second snippets, not raw datasets. In
`ENVIRONMENT=development` (the default), the streamer generates a deterministic
microvolt-like fallback matrix when no `.npy` artifact is available.

The ingestion WebSocket accepts the documented public packet format:

```json
{"timestamp": 1790419200.125, "channels": ["Fp1", "Fp2"], "data": [[-12.45, -14.21]], "sampling_rate": 250}
```

`data` is sample-major on the wire and is normalized once at the boundary;
downstream modules retain their channel-major device contract. The development wake cue is 15 Hz. Idle windows are never sent by the dashboard simulator.

For direct injection into a session, use this authenticated CLI flow. It deliberately bypasses the idle scanner. Run it in the activated backend environment.

```bash
API=http://localhost:8000/api/v1
export NIVO_TOKEN=$(curl -fsS -X POST "$API/auth/demo" | python -c 'import json,sys;print(json.load(sys.stdin)["access_token"])')
SESSION=$(curl -fsS -X POST -H "Authorization: Bearer $NIVO_TOKEN" "$API/sessions" | python -c 'import json,sys;print(json.load(sys.stdin)["id"])')
python -m simulator.mock_hardware_streamer --session "$SESSION"
```

Use `--artifact data/mock_signals/example.npy` to select a file or `--loop` for repeated playback. Temporary connection failures trigger bounded retries in both modes. Batches default to 100 ms. Set NIVO_STREAM_BATCH_MS to adjust them.

### Importing an OpenBCI CSV

OpenBCI GUI exports place time in column 0, EEG in columns 1–8, and auxiliary
data after that. Convert the first six EEG channels to a 20-second artifact:

```bash
python3 scripts/convert_openbci_csv.py OpenBCI-RAW-New_Alpha.csv
```

The importer ignores `%` metadata lines, centers electrode DC offsets, and
robustly scales the result before saving `data/mock_signals/example.npy`. This
is necessary for raw recordings with large offsets to pass the pipeline's
artifact safeguards.
