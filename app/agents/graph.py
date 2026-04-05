"""Grafo principal de agentes en LangGraph.

Recorrido:
    START -> supervisor_node -> [traffic | civil | laboral | consumidor | privacidad | out_of_domain] -> END
"""

from __future__ import annotations

import logging

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, StateGraph

from app.agents.civil_agent import (
    civil_agent_node,
    consumer_agent_node,
    labor_agent_node,
    privacy_agent_node,
)
from app.agents.prompts import OUT_OF_DOMAIN_RESPONSE
from app.agents.state import AgentState
from app.agents.supervisor import supervisor_node
from app.agents.traffic_agent import traffic_agent_node

logger = logging.getLogger(__name__)


async def out_of_domain_node(state: AgentState) -> dict:
    """Devuelve una respuesta fija cuando la consulta cae fuera del alcance."""
    return {
        "final_answer": OUT_OF_DOMAIN_RESPONSE,
        "retrieved_docs": [],
    }


def route_by_domain(state: AgentState) -> str:
    """Decide qué nodo sigue según el dominio detectado."""
    domain = state.get("domain", "fuera_de_dominio")
    mapping = {
        "transito": "traffic_agent",
        "civil": "civil_agent",
        "laboral": "labor_agent",
        "consumidor": "consumer_agent",
        "privacidad": "privacy_agent",
        "fuera_de_dominio": "out_of_domain",
    }
    return mapping.get(domain, "out_of_domain")


def build_graph() -> StateGraph:
    graph = StateGraph(AgentState)

    graph.add_node("supervisor", supervisor_node)
    graph.add_node("traffic_agent", traffic_agent_node)
    graph.add_node("civil_agent", civil_agent_node)
    graph.add_node("labor_agent", labor_agent_node)
    graph.add_node("consumer_agent", consumer_agent_node)
    graph.add_node("privacy_agent", privacy_agent_node)
    graph.add_node("out_of_domain", out_of_domain_node)

    graph.add_edge(START, "supervisor")
    graph.add_conditional_edges(
        "supervisor",
        route_by_domain,
        {
            "traffic_agent": "traffic_agent",
            "civil_agent": "civil_agent",
            "labor_agent": "labor_agent",
            "consumer_agent": "consumer_agent",
            "privacy_agent": "privacy_agent",
            "out_of_domain": "out_of_domain",
        },
    )

    # Todos los caminos cierran aquí porque cada agente ya entrega la respuesta final.
    for node in (
        "traffic_agent",
        "civil_agent",
        "labor_agent",
        "consumer_agent",
        "privacy_agent",
        "out_of_domain",
    ):
        graph.add_edge(node, END)

    return graph


_compiled_graph = build_graph().compile()


async def get_agent_response(
    phone_hash: str,
    message: str,
    history: list[dict],
) -> str:
    """Ejecuta el grafo y devuelve la respuesta final."""
    # Convertimos el historial al formato que entiende LangChain.
    lc_messages: list[HumanMessage | AIMessage] = []
    for turn in history:
        if turn["role"] == "human":
            lc_messages.append(HumanMessage(content=turn["content"]))
        else:
            lc_messages.append(AIMessage(content=turn["content"]))

    lc_messages.append(HumanMessage(content=message))

    initial_state: AgentState = {
        "messages": lc_messages,
        "user_id": phone_hash,
        "domain": "",
        "retrieved_docs": [],
        "final_answer": "",
    }

    result = await _compiled_graph.ainvoke(initial_state)

    answer: str = result.get("final_answer", "")
    if not answer:
        answer = (
            "Lo siento, no pude procesar tu consulta en este momento. "
            "Por favor, intenta de nuevo más tarde."
        )

    return answer
