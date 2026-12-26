"""Stream static public-style EEG artifacts to NIVO's ingestion WebSocket.

Run after creating a session:
``python -m simulator.mock_hardware_streamer --session nivo_xxx --loop``.
The default artifact is generated only when no local .npy/.json artifact exists.
"""

import argparse
import asyncio
import json
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import websockets

from backend.app.core.config import settings

DEFAULT_CHANNELS = ["Fp1", "Fp2", "C3", "C4", "O1", "O2"]


def generate_artifact(
    seconds: float = 20, sampling_rate: int = 250, channels: int = 6
) -> np.ndarray:
    """Create a deterministic microvolt-like sample-major fallback artifact."""
    rng = np.random.default_rng(42)
    t = np.arange(int(seconds * sampling_rate)) / sampling_rate
    hz = np.select([t < 5, t < 8, t < 12, t < 16], [5, 15, 22, 12], 4)
    return (
        3 * np.sin(2 * np.pi * hz * t)[:, None]
        + rng.normal(0, 0.25, (len(t), channels))
    ).astype(np.float32)


def load_artifact(path: str | None = None) -> tuple[np.ndarray, list[str]]:
    if settings.environment.lower() != "development":
        raise RuntimeError("MockHardwareStreamer is limited to ENVIRONMENT=development")
    root = Path(settings.mock_signal_dir)
    selected = (
        Path(path)
        if path
        else next(iter([*root.glob("*.npy"), *root.glob("*.json")]), None)
        if root.exists()
        else None
    )
    if not path and (root / "example.npy").exists():
        selected = root / "example.npy"
    if path and not selected.is_file():
        raise FileNotFoundError(path)
    if selected and selected.exists():
        data = (
            np.load(selected)
            if selected.suffix == ".npy"
            else np.asarray(json.loads(selected.read_text())["data"])
        )
        data = data.astype(float)
        if (
            data.ndim != 2
            or len(data) == 0
            or not 1 <= data.shape[1] <= len(DEFAULT_CHANNELS)
            or not np.isfinite(data).all()
        ):
            raise ValueError("mock artifact must be [time][channel]")
        return data, DEFAULT_CHANNELS[: data.shape[1]]
    return generate_artifact(), DEFAULT_CHANNELS


class MockHardwareStreamer:
    def __init__(
        self,
        session_id: str,
        url: str = "ws://localhost:8000",
        artifact: str | None = None,
        batch_ms: int = settings.stream_batch_ms,
        on_log: Callable[[str], None] | None = None,
    ):
        self.session_id, self.url, self.batch_ms = session_id, url.rstrip("/"), batch_ms
        self.data, self.channels = load_artifact(artifact)
        self.on_log = on_log

    def log(self, message: str) -> None:
        if self.on_log:
            self.on_log(message)

    async def scan(self, detector, run):
        n = settings.sampling_rate
        self.log("Local idle · scanning for NIVO")
        for end in range(n, len(self.data) + 1, n):
            await asyncio.sleep(1)
            cue = detector.predict(self.data[end - n : end].T, end / n)
            run["wake_confidence"] = cue["confidence"]
            if cue["wake"]:
                self.log("NIVO detected")
                self.data = self.data[end:]
                return True
        return False

    async def stream(self, loop=False, token="", status=None):
        chunk = max(1, round(settings.sampling_rate * self.batch_ms / 1000))

        async def packets():
            while True:
                for start in range(0, len(self.data), chunk):
                    yield {
                        "timestamp": time.time(),
                        "channels": self.channels,
                        "data": self.data[start : start + chunk].tolist(),
                        "sampling_rate": settings.sampling_rate,
                        "device": "mock-public-artifact",
                    }
                    await asyncio.sleep(self.batch_ms / 1000)
                if not loop:
                    return

        return await transmit(
            self.url, self.session_id, token, packets(), self.log, status
        )


async def transmit(url, session_id, token, packets, log=print, status=None):
    endpoint = f"{url}/ws/v1/ingest/{session_id}"
    iterator = aiter(packets)
    pending = await anext(iterator, None)
    failures = 0
    seq = 0
    reply = None
    while True:
        try:
            async with websockets.connect(
                endpoint,
                additional_headers={"Authorization": "Bearer " + token},
                open_timeout=3,
                close_timeout=1,
            ) as socket:
                ack = json.loads(await socket.recv())
                if status is not None:
                    status.update(connected=True, state="STREAMING")
                log("WebSocket connected")
                seq = max(seq, ack.get("next", 0))
                if (
                    pending is not None
                    and pending.get("seq", -1) >= 0
                    and pending["seq"] < seq
                ):
                    pending = await anext(iterator, None)
                while pending is not None:
                    pending["seq"] = seq
                    await socket.send(json.dumps(pending))
                    reply = json.loads(await asyncio.wait_for(socket.recv(), 40))
                    if reply["type"] == "error":
                        raise ValueError(reply["message"])
                    if reply["type"] == "intent":
                        log(
                            reply["event"]["intent"] + " · " + reply["result"]["action"]
                        )
                    failures = 0
                    seq += 1
                    pending = await anext(iterator, None)
                await socket.send('{"type":"end"}')
                await socket.recv()
                return reply
        except (OSError, websockets.WebSocketException):
            failures += 1
            if failures > 3:
                raise
            if status is not None:
                status.update(connected=False, state="RECONNECTING")
            log("Connection lost · reconnecting")
            await asyncio.sleep(0.25 * 2**failures)
        finally:
            if status is not None:
                status["connected"] = False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True)
    parser.add_argument("--url", default="ws://localhost:8000")
    parser.add_argument("--artifact")
    parser.add_argument("--loop", action="store_true")
    import os

    parser.add_argument("--token", default=os.getenv("NIVO_TOKEN"))
    args = parser.parse_args()
    if not args.token:
        parser.error("Set NIVO_TOKEN or supply --token")
    asyncio.run(
        MockHardwareStreamer(args.session, args.url, args.artifact).stream(
            args.loop, args.token or ""
        )
    )


if __name__ == "__main__":
    main()
