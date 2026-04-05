"""Esquema del estado compartido entre los nodos del grafo."""

from __future__ import annotations

from typing import Annotated, TypedDict

from langgraph.graph.message import add_messages


class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    user_id: str
    domain: str
    retrieved_docs: list[dict]
    final_answer: str
