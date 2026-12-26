from typing import TypedDict

import httpx
from langgraph.graph import END, START, StateGraph


class State(TypedDict, total=False):
    request: dict
    workspace: dict
    response: str
    action: str


class AIAgent:
    def __init__(self, provider):
        self.provider = provider
        graph = StateGraph(State)
        graph.add_node("answer", self.answer)
        graph.add_node("tools", self.tools)
        graph.add_conditional_edges(
            START,
            lambda s: "answer" if s["request"]["intent"] == "ASK_AI" else "tools",
            ["answer", "tools"],
        )
        for node in ("answer", "tools"):
            graph.add_edge(node, END)
        self.graph = graph.compile()

    async def answer(self, state):
        try:
            response = await self.provider.generate(state["request"])
            if not isinstance(response, str):
                raise ValueError()
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            return {"action": "error", "response": "AI provider unavailable"}
        return {"action": "answer", "response": response}

    def tools(self, state):
        req = state["request"]
        intent = req["intent"]
        w = dict(state["workspace"])
        items = w["items"]
        i = w["index"]
        action = {
            "SEARCH": "search",
            "SELECT": "select",
            "NEXT": "navigate_next",
            "BACK": "navigate_back",
            "CANCEL": "cancel",
        }[intent]
        if intent == "SEARCH":
            query = req["context"]["input_field_buffer"].casefold()
            items = [line for line in w["catalog"] if query in line.casefold()]
            w.update(items=items, index=0, selected=None)
            response = f"{len(items)} matches. " + (items[0] if items else "")
        elif intent == "CANCEL":
            w.update(items=w["catalog"], index=0, selected=None)
            response = "Search and selection cleared"
        elif not items:
            response = "No results"
        elif intent == "SELECT":
            w["selected"] = items[i]
            response = "Selected " + items[i]
        else:
            w["index"] = (i + (1 if intent == "NEXT" else -1)) % len(items)
            response = items[w["index"]]
        return {"action": action, "response": response, "workspace": w}

    def workspace(self):
        from pathlib import Path

        catalog = [
            line.strip()
            for line in (Path(__file__).resolve().parents[3] / "README.md")
            .read_text()
            .splitlines()
            if line.strip()
        ]
        return {"catalog": catalog, "items": catalog, "index": 0, "selected": None}

    async def act(self, request, workspace=None):
        if workspace is None:
            workspace = self.workspace()
        result = await self.graph.ainvoke({"request": request, "workspace": workspace})
        if workspace is not result["workspace"]:
            workspace.update(result["workspace"])
        return {
            "response": result["response"],
            "action": result["action"],
            "selected": workspace["selected"],
        }
