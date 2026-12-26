import asyncio
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from starlette.websockets import WebSocketDisconnect

from backend.app import calibration, main
from backend.app import storage as db
from backend.app.ai.agent import AIAgent
from backend.app.biosignal.simulation import SimulationAdapter
from backend.app.gateway.providers import provider
from backend.app.wake_detection.detector import WakeDetector
from simulator.mock_hardware_streamer import load_artifact


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine = create_engine(
        os.getenv("NIVO_TEST_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    )
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(calibration, "root", tmp_path)
    monkeypatch.setattr(main, "agent", AIAgent(provider("mock")))
    with TestClient(main.app) as c:
        yield c
    engine.dispose()


def login(c):
    token = c.post("/api/v1/auth/demo").json()["access_token"]
    c.headers["authorization"] = "Bearer " + token


def create(c):
    return c.post("/api/v1/sessions", json={"task": "simulation"}).json()["id"]


def test_auth_and_isolation(client):
    assert client.get("/api/v1/models").status_code == 401
    creds = {"username": uuid4().hex, "password": "correct horse battery"}
    assert client.post("/api/v1/auth/register", json=creds).status_code == 200
    assert (
        client.post(
            "/api/v1/auth/login", json={**creds, "password": "wrong password"}
        ).status_code
        == 401
    )
    token = client.post("/api/v1/auth/login", json=creds).json()["access_token"]
    client.headers["authorization"] = "Bearer " + token
    key = create(client)
    login(client)
    assert client.get("/api/v1/sessions/" + key).status_code == 404
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/v1/ingest/" + key):
            pass


def test_idle_stop(client):
    login(client)
    run = client.post("/api/v1/simulations/start").json()
    assert run["session"] is None and not run["simulation"]["connected"]
    path = "/api/v1/simulations/" + run["simulation"]["id"]
    assert client.post(path + "/stop").json()["status"] == "STOPPED"
    assert client.get(path).json()["session"] is None


def test_artifact_lifecycle(client):
    data, _ = load_artifact("data/mock_signals/example.npy")
    assert data.shape == (5000, 6)
    detector = WakeDetector()
    for end in range(250, 1501, 250):
        assert detector.predict(data[end - 250 : end].T, end / 250)["wake"] == (
            end == 1500
        )
    login(client)
    key = create(client)
    with client.websocket_connect("/ws/v1/ingest/" + key) as ws:
        assert ws.receive_json()["state"] == "LISTENING"
        ws.send_json({"data": [[]]})
        assert ws.receive_json()["type"] == "error"
        actions = []
        for i in range(1500, len(data), 25):
            ws.send_json({"data": data[i : i + 25].tolist()})
            result = ws.receive_json()
            if result["type"] == "intent":
                actions.append(result["result"]["action"])
        assert actions == ["search", "navigate_next", "cancel"]
        ws.send_json({"type": "end"})
        assert ws.receive_json()["type"] == "ended"
    db.engine.dispose()
    assert key not in main.sessions.sessions
    session = client.get("/api/v1/sessions/" + key).json()
    assert session["state"] == "SLEEP" and session["ended_at"]
    assert len(session["channel_quality"]) == 6
    assert len(session["intents"]) == 3


def test_reconnect(client):
    login(client)
    key = create(client)
    url = "/ws/v1/session/" + key
    with client.websocket_connect(url) as ws:
        ws.receive_json()
        ws.send_json({"samples": SimulationAdapter().window("SEARCH").tolist()})
        assert ws.receive_json()["type"] == "intent"
        ws.close(code=1011)
    with client.websocket_connect(url) as ws:
        assert ws.receive_json()["next"] == 1
        ws.send_json({"type": "end"})
        ws.receive_json()


def test_training(client):
    login(client)
    key = client.post("/api/v1/calibration/start", json={"trials": 6}).json()[
        "calibration_id"
    ]
    body = {"calibration_id": key}
    assert client.post("/api/v1/calibration/complete", json=body).status_code == 422
    device = SimulationAdapter()
    for label in ["REST", "NIVO", "SELECT"] * 2:
        samples = device.window("SEARCH" if label == "SELECT" else label)
        response = client.post(
            f"/api/v1/calibration/{key}/trials",
            json={"samples": samples.tolist(), "label": label},
        )
        assert response.status_code == 200
    result = client.post("/api/v1/calibration/complete", json=body).json()
    assert result["accuracy"] == 1
    model = client.post("/api/v1/models/train", json=body).json()
    assert result["model_version"] != model["model_version"]
    sid = create(client)
    assert main.sessions.get(sid).model_version == model["model_version"]
    detector = WakeDetector(model=main.active[sid]["model"])
    assert not detector.predict(device.window("REST"))["wake"]
    assert detector.predict(device.window("NIVO"))["wake"]
    with client.websocket_connect("/ws/v1/session/" + sid) as ws:
        ws.receive_json()
        ws.send_json({"samples": device.window("SEARCH").tolist()})
        assert ws.receive_json()["event"]["intent"] == "SELECT"
        ws.send_json({"type": "end"})
        ws.receive_json()
    login(client)
    assert len(client.get("/api/v1/models").json()) == 1
    assert client.post("/api/v1/models/train", json=body).status_code == 404


def test_context_and_tools():
    from backend.app.core.schemas import IntentEvent, Source

    event = IntentEvent(
        session_id="demo", intent="ASK_AI", confidence=0.9, source=Source(device="test")
    )
    request = main.ContextEngine().build(event, task="demo")
    assert "samples" not in str(request)
    agent = AIAgent(provider("mock"))

    async def run():
        workspace = agent.workspace()
        result = await agent.act(request, workspace)
        assert "web_browser" in result["response"]
        for intent in ["NEXT", "BACK", "SELECT"]:
            result = await agent.act({**request, "intent": intent}, workspace)
        assert result["selected"] == workspace["catalog"][0]

    asyncio.run(run())


def test_ollama_contract(monkeypatch):
    import httpx

    async def post(self, url, json):
        assert url.endswith("/api/generate") and json["prompt"] == "Hello"
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"response": "Hi"}
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert (
        asyncio.run(
            provider("ollama").generate({"context": {"input_field_buffer": "Hello"}})
        )
        == "Hi"
    )


def test_revoked_token(client):
    login(client)
    assert client.post("/api/v1/auth/logout").is_success
    assert client.post("/api/v1/sessions").status_code == 401


def test_unknown_artifact(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_artifact(str(tmp_path / "missing.npy"))


def test_provider_failure(monkeypatch):
    import httpx

    async def fail(self, request):
        raise httpx.ReadTimeout("timeout")

    gateway = provider("ollama")
    monkeypatch.setattr(type(gateway), "generate", fail)
    result = asyncio.run(AIAgent(gateway).act({"intent": "ASK_AI", "context": {}}))
    assert result["action"] == "error"
