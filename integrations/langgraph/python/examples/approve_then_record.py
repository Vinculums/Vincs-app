from __future__ import annotations

import os
from datetime import date
from uuid import uuid4
from typing import Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from vinc_client import VincClient

from vinc_langgraph import get_vinc_context, record_episode


class ReviewState(TypedDict, total=False):
    question: str
    context: str | None
    draft: str
    approved: bool
    about: list[str]
    written: dict[str, Any] | None
    episode_id: str
    episode_date: str


def build_graph(reader: VincClient, writer: VincClient, review=None, *, checkpointer=None):
    review = review or (lambda question, context: f"Reviewed: {question}")

    def context_node(state: ReviewState) -> ReviewState:
        return {"context": get_vinc_context(reader, state["question"]),
                "episode_id": state.get("episode_id") or f"episode:review-{uuid4().hex}",
                "episode_date": state.get("episode_date") or date.today().isoformat()}

    def review_node(state: ReviewState) -> ReviewState:
        return {"draft": review(state["question"], state.get("context"))}

    def approve_node(state: ReviewState) -> ReviewState:
        return {"approved": bool(interrupt({"draft": state["draft"]}))}

    def record_node(state: ReviewState) -> ReviewState:
        if not state.get("approved"):
            return {"written": None}
        return {"written": record_episode(writer, state["draft"], about=state.get("about") or [],
                                           episode_id=state["episode_id"], date=state["episode_date"])}

    graph = StateGraph(ReviewState)
    graph.add_node("context", context_node)
    graph.add_node("review", review_node)
    graph.add_node("approve", approve_node)
    graph.add_node("record", record_node)
    graph.add_edge(START, "context")
    graph.add_edge("context", "review")
    graph.add_edge("review", "approve")
    graph.add_edge("approve", "record")
    graph.add_edge("record", END)
    return graph.compile(checkpointer=checkpointer if checkpointer is not None else InMemorySaver())


if __name__ == "__main__":
    app = build_graph(VincClient(), VincClient(os.environ["VINC_WRITE_KEY"]))
    config = {"configurable": {"thread_id": "review-1"}}
    paused = app.invoke({"question": "Does the new secondary button meet contrast on dark?",
                         "about": []}, config)
    print("waiting for approval:", paused["__interrupt__"][0].value)
    print(app.invoke(Command(resume=input("approve? [y/N] ").lower() == "y"), config))
