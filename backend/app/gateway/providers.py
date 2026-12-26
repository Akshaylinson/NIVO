from abc import ABC, abstractmethod


class AIProvider(ABC):
    async def available(self):
        return True

    @abstractmethod
    async def generate(self, request: dict) -> str: ...
    async def stream(self, request: dict):
        yield await self.generate(request)

    async def execute(self, request: dict) -> dict:
        return {"response": await self.generate(request)}


class MockProvider(AIProvider):
    async def generate(self, request):
        return f"NIVO received {request['intent']} for {request['context']['current_application']}."


class OllamaProvider(AIProvider):
    def __init__(self, url, model):
        self.url = url.rstrip("/")
        self.model = model

    async def available(self):
        import httpx

        try:
            async with httpx.AsyncClient(timeout=2) as client:
                result = await client.post(
                    self.url + "/api/show", json={"model": self.model}
                )
                return result.is_success
        except httpx.HTTPError:
            return False

    async def generate(self, request):
        import httpx

        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                self.url + "/api/generate",
                json={
                    "model": self.model,
                    "prompt": request["context"]["input_field_buffer"],
                    "stream": False,
                },
            )
            response.raise_for_status()
            return response.json()["response"]


def provider(name):
    import os

    if name == "mock":
        return MockProvider()
    if name == "ollama":
        return OllamaProvider(
            os.getenv("NIVO_OLLAMA_URL", "http://localhost:11434"),
            os.getenv("NIVO_OLLAMA_MODEL", "llama3.2"),
        )
    raise ValueError("Expected NIVO_AI_PROVIDER=mock or ollama")
