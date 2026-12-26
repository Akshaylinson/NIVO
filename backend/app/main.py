import asyncio
import os
import time
from contextlib import asynccontextmanager
from uuid import uuid4

import numpy as np
from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware

from backend.app import calibration
from backend.app import storage as db
from backend.app.ai.agent import AIAgent
from backend.app.biosignal.ingestion import normalize_packet
from backend.app.context.engine import ContextEngine
from backend.app.core.config import settings
from backend.app.core.schemas import (
    ContextRequest,
    IntentEvent,
    SessionState,
    SessionView,
    Source,
)
from backend.app.gateway.providers import provider
from backend.app.intent.classifier import BaselineIntentClassifier
from backend.app.intent.confidence import ConfidenceLayer
from backend.app.sessions.manager import SessionManager
from backend.app.wake_detection.detector import WakeDetector
from ml.spectral import predict
from simulator.mock_hardware_streamer import MockHardwareStreamer


@asynccontextmanager
async def lifespan(app):
    await asyncio.to_thread(db.migrate)
    yield
    for task in list(tasks.values()):
        task.cancel()
    await asyncio.gather(*tasks.values(), return_exceptions=True)
    for key in list(active):
        await finish(key)


app = FastAPI(title="NIVO", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv(
        "NIVO_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(db.auth)
app.include_router(calibration.router)
sessions = SessionManager()
classifier = BaselineIntentClassifier()
agent = AIAgent(provider(settings.ai_provider))
active = {}
runs = {}
tasks = {}


@app.get("/health")
def health():
    return {"status": "ok", "protocol_version": settings.protocol_version}


@app.get("/api/v1/config")
def config(user=Depends(db.current)):
    return {
        "sampling_rate": settings.sampling_rate,
        "channels": settings.channels,
        "wake_threshold": settings.wake_threshold,
        "intent_threshold": settings.intent_threshold,
        "ai_provider": settings.ai_provider,
        "raw_eeg_policy": "active-session-only",
    }


async def latest(user):
    return next(iter(await asyncio.to_thread(db.history, user)), None)


async def finish(key):
    state = active.pop(key, None)
    if state is None:
        return
    if state.get("expiry") and state["expiry"] != asyncio.current_task():
        state["expiry"].cancel()
    s = sessions.end(key)
    await asyncio.to_thread(db.save, s)
    sessions.sessions.pop(key, None)


async def expire(key, delay):
    await asyncio.sleep(delay)
    if key in active and not active[key]["connected"]:
        await finish(key)


async def create(user, context, model, run=None):
    s = sessions.create(user, "mock-public-artifact" if run else "simulation")
    if model:
        s.model_version = model["version"]
    await asyncio.to_thread(db.save, s, True)
    active[s.id] = {
        "run": run,
        "context": context,
        "model": model,
        "workspace": agent.workspace(),
        "gate": ConfidenceLayer(settings.intent_threshold),
        "last": None,
        "buffer": None,
        "seq": 0,
        "connected": False,
        "expiry": asyncio.create_task(expire(s.id, 300)),
    }
    return s


@app.post("/api/v1/sessions", response_model=SessionView)
async def create_session(
    context: ContextRequest = ContextRequest(), user=Depends(db.current)
):
    return await create(user, context, await latest(user))


@app.get("/api/v1/sessions/{key}", response_model=SessionView)
async def session(key: str, user=Depends(db.current)):
    s = sessions.get(key)
    if s and s.user_id == user:
        return s
    data = await asyncio.to_thread(db.get, db.sessions, key, user)
    if data is None:
        raise HTTPException(404, "Session not found")
    return data


def owned_run(key, user):
    run = runs.get(key)
    if not run or run["owner"] != user:
        raise HTTPException(404, "Simulation not found")
    return run


@app.post("/api/v1/simulations/start")
async def start_simulation(
    request: Request,
    context: ContextRequest = ContextRequest(task="simulation"),
    user=Depends(db.current),
):
    if settings.environment != "development":
        raise HTTPException(403, "Development only")
    token = request.headers["authorization"][7:]
    url = os.getenv(
        "NIVO_WS_URL", f"ws://127.0.0.1:{request.scope['server'][1] or 8000}"
    )
    key = uuid4().hex
    run = runs[key] = {
        "id": key,
        "owner": user,
        "state": "IDLE",
        "packets": 0,
        "connected": False,
        "logs": [],
        "wake_confidence": 0,
        "provider": settings.ai_provider,
        "session_id": None,
    }

    def log(message):
        run["logs"].append({"timestamp": time.strftime("%H:%M:%S"), "message": message})
        run["logs"] = run["logs"][-100:]

    async def check_provider():
        run["provider_status"] = (
            "ready" if await agent.provider.available() else "unavailable"
        )

    async def simulate():
        try:
            streamer = await asyncio.to_thread(
                MockHardwareStreamer, "", url, on_log=log
            )
            model = await latest(user)
            if await streamer.scan(WakeDetector(model=model), run):
                s = await create(user, context, model, run)
                streamer.session_id = run["session_id"] = s.id
                run["state"] = "CONNECTING"
                await check_provider()
                await streamer.stream(token=token, status=run)
            else:
                log("Finished without a wake cue")
            run["state"] = "COMPLETE"
        except asyncio.CancelledError:
            run["state"] = "STOPPED"
            log("Stopped by dashboard")
        except Exception as exc:
            run["state"] = "ERROR"
            log(str(exc))
        finally:
            sid = run["session_id"]
            if sid in active and not active[sid]["connected"]:
                await finish(sid)
            tasks.pop(key, None)

    tasks[key] = asyncio.create_task(simulate())
    asyncio.get_running_loop().call_later(3600, runs.pop, key, None)
    return {"session": None, "simulation": run.copy()}


@app.post("/api/v1/simulations/{key}/stop")
async def stop_simulation(key: str, user=Depends(db.current)):
    run = owned_run(key, user)
    if key not in tasks:
        raise HTTPException(409, "Simulation is not running")
    tasks[key].cancel()
    await asyncio.gather(tasks[key], return_exceptions=True)
    return {"status": run["state"]}


@app.get("/api/v1/simulations/{key}")
async def simulation_status(key: str, user=Depends(db.current)):
    run = owned_run(key, user)
    s = await session(run["session_id"], user) if run["session_id"] else None
    return {"session": s, "simulation": run}


async def process(s, state, packet):
    frame = normalize_packet(packet)
    samples = np.asarray(frame.samples, dtype=float)
    n = settings.sampling_rate
    if (
        frame.sampling_rate != n
        or samples.ndim != 2
        or not 1 <= len(samples) <= 32
        or not 1 <= samples.shape[1] <= n
        or not np.isfinite(samples).all()
    ):
        raise ValueError("Expected up to one second of finite samples")
    buf = state["buffer"]
    x = samples if buf is None else np.concatenate([buf, samples], axis=1)
    state["buffer"] = x[:, n:] if x.shape[1] > n else None
    if x.shape[1] < n:
        state["buffer"] = x
        return {"type": "telemetry", "quality": s.signal_quality}
    start = time.perf_counter()
    x = x[:, :n]
    s.channel_quality = np.where(
        x.std(axis=1) > 1e-6, (abs(x) <= 4).mean(axis=1), 0.0
    ).tolist()
    s.signal_quality = float(np.mean(s.channel_quality))
    intent, score = await asyncio.to_thread(predict, x, state["model"], classifier)
    if not intent or score < settings.intent_threshold:
        state["last"] = None
    elif intent != state["last"] and state["gate"].accept(intent, score):
        state["last"] = intent
        sessions.transition(s.id, SessionState.PROCESSING)
        event = IntentEvent(
            session_id=s.id,
            intent=intent,
            confidence=score,
            source=Source(device=frame.device),
        )
        context = state["context"]
        docket = ContextEngine().build(
            event, context.application, context.task or "simulation"
        )
        result = await agent.act(docket, state["workspace"])
        s.intents.append(event)
        s.results.append(result)
        s.latency_ms = round((time.perf_counter() - start) * 1000, 2)
        sessions.transition(s.id, SessionState.RESPONDING)
        sessions.transition(s.id, SessionState.LISTENING)
        await asyncio.to_thread(db.save, s, False, docket)
        return {
            "type": "intent",
            "event": event.model_dump(mode="json"),
            "result": result,
            "quality": s.signal_quality,
        }
    return {
        "type": "telemetry",
        "quality": s.signal_quality,
        "candidate": intent,
        "confidence": score,
    }


@app.websocket("/ws/v1/session/{key}")
@app.websocket("/ws/v1/ingest/{key}")
async def stream(websocket: WebSocket, key: str):
    user = await asyncio.to_thread(
        db.identify, websocket.headers.get("authorization", "")
    )
    state = active.get(key)
    s = sessions.get(key)
    if not user or not state or s.user_id != user or state["connected"]:
        await websocket.close(code=4403)
        return
    state["expiry"].cancel()
    state["connected"] = True
    ended = False
    try:
        await websocket.accept()
        if s.state == SessionState.STARTING:
            sessions.transition(key, SessionState.LISTENING)
        await websocket.send_json(
            {
                "type": "state",
                "state": "LISTENING",
                "session_id": key,
                "next": state["seq"],
            }
        )
        while True:
            try:
                packet = await asyncio.wait_for(websocket.receive_json(), 60)
                if not isinstance(packet, dict):
                    raise ValueError()
                if packet.get("type") == "end":
                    ended = True
                    await finish(key)
                    await websocket.send_json({"type": "ended"})
                    break
                if packet.get("seq", state["seq"]) != state["seq"]:
                    raise ValueError()
                reply = await process(s, state, packet)
                state["seq"] += 1
                if state["run"]:
                    state["run"]["packets"] += 1
            except (ValueError, TypeError, OverflowError, OSError):
                if s.state != SessionState.LISTENING:
                    raise
                reply = {
                    "type": "error",
                    "message": "Invalid signal packet or sequence",
                }
            await websocket.send_json(reply)
    except WebSocketDisconnect as exc:
        ended = exc.code in (1000, 1001)
    except TimeoutError:
        ended = True
    finally:
        state["connected"] = False
        if ended or s.state != SessionState.LISTENING:
            await finish(key)
        elif key in active:
            state["expiry"] = asyncio.create_task(expire(key, 15))
