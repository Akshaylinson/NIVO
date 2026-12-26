"""Local wake loop. No backend connection while sleeping."""

import asyncio
import os
import time

import httpx

from backend.app.biosignal.simulation import SimulationAdapter
from backend.app.wake_detection.detector import WakeDetector
from simulator.mock_hardware_streamer import transmit

API = os.getenv("NIVO_API", "http://localhost:8000")


class LocalBioEngine:
    def __init__(self, model=None):
        self.device = SimulationAdapter()
        self.wake = WakeDetector(model=model)

    async def run_demo(self, intent="SEARCH"):
        await self.device.connect()
        await self.device.start_stream()
        try:
            result = self.wake.predict(self.device.window("NIVO"), time.monotonic())
            if not result["wake"]:
                return {"woke": False, **result}
            async with httpx.AsyncClient(base_url=API) as client:
                token = (
                    os.getenv("NIVO_TOKEN")
                    or (await client.post("/api/v1/auth/demo")).json()["access_token"]
                )
                response = await client.post(
                    "/api/v1/sessions", headers={"Authorization": "Bearer " + token}
                )
                response.raise_for_status()
                key = response.json()["id"]

            async def packets():
                yield {"samples": self.device.window(intent).tolist()}

            message = await transmit(
                API.replace("http", "ws", 1), key, token, packets()
            )
            return {
                "woke": True,
                "wake_confidence": result["confidence"],
                "session_id": key,
                "message": message,
            }
        finally:
            await self.device.stop_stream()
            await self.device.disconnect()


if __name__ == "__main__":
    print(asyncio.run(LocalBioEngine().run_demo()))
