"""LangGraph Studio 探针图：最小回显图，用于验证 dev server / Studio API。"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class State(TypedDict, total=False):
    text: str
    reply: str


def echo(state: State) -> dict:
    return {"reply": f"studio:{state.get('text', '')}"}


builder = StateGraph(State)
builder.add_node("echo", echo)
builder.add_edge(START, "echo")
builder.add_edge("echo", END)
graph = builder.compile()
