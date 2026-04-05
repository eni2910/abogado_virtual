"""Nodos especialistas por dominio: civil, laboral, consumidor y privacidad."""

from __future__ import annotations

import logging
from typing import Callable, Coroutine

from langchain_openai import ChatOpenAI

from app.agents.prompts import (
    CIVIL_AGENT_PROMPT,
    CONSUMER_AGENT_PROMPT,
    DISCLAIMER,
    LABOR_AGENT_PROMPT,
    PRIVACY_AGENT_PROMPT,
)
from app.agents.state import AgentState
from app.config import get_settings

logger = logging.getLogger(__name__)

# Si el recuperador todavía no está listo, el agente sigue respondiendo sin contexto.
try:
    from app.rag.retriever import similarity_search as _similarity_search
except Exception:  # noqa: BLE001
    logger.warning("El recuperador RAG no está disponible; los agentes responderán sin contexto")

    async def _similarity_search(query: str, domain: str | None = None, k: int | None = None) -> list[dict]:  # type: ignore[misc]
        return []


def _format_context(docs: list[dict]) -> str:
    if not docs:
        return "(No se encontraron artículos relevantes en la base legal.)"

    parts: list[str] = []
    for i, doc in enumerate(docs, 1):
        source = doc.get("source", "fuente desconocida")
        article = doc.get("article", "")
        header = f"[{i}] {source}"
        if article:
            header += f" - Art. {article}"
        parts.append(f"{header}\n{doc['text']}")
    return "\n\n".join(parts)


DomainNodeFn = Callable[[AgentState], Coroutine[None, None, dict]]


def make_domain_agent_node(domain: str, system_prompt: str) -> DomainNodeFn:
    """Crea un nodo asíncrono especializado para un dominio legal."""

    async def _node(state: AgentState) -> dict:
        settings = get_settings()
        last_message = state["messages"][-1]

        # Primero buscamos artículos útiles para que la respuesta no salga de la nada.
        try:
            docs = await _similarity_search(
                query=last_message.content,
                domain=domain,
                k=settings.rag_top_k,
            )
        except Exception:
            logger.exception("La recuperación RAG falló en el agente %s", domain)
            docs = []

        context = _format_context(docs)

        # Armamos el mensaje del sistema con contexto legal y el historial de la charla.
        system_msg = (
            f"{system_prompt}\n\n"
            f"CONTEXTO LEGAL:\n{context}\n\n"
            f"AVISO:\n{DISCLAIMER}"
        )
        chat_messages = [{"role": "system", "content": system_msg}]
        for msg in state["messages"]:
            role = "user" if msg.type == "human" else "assistant"
            chat_messages.append({"role": role, "content": msg.content})

        # Con todo el contexto listo, le pedimos al modelo la respuesta final.
        llm = ChatOpenAI(
            model=settings.openai_chat_model,
            temperature=settings.openai_temperature,
            api_key=settings.openai_api_key,
        )
        response = await llm.ainvoke(chat_messages)

        return {
            "final_answer": response.content,
            "retrieved_docs": docs,
        }

    _node.__name__ = f"{domain}_agent_node"
    _node.__qualname__ = f"{domain}_agent_node"
    return _node


civil_agent_node: DomainNodeFn = make_domain_agent_node("civil", CIVIL_AGENT_PROMPT)
labor_agent_node: DomainNodeFn = make_domain_agent_node("laboral", LABOR_AGENT_PROMPT)
consumer_agent_node: DomainNodeFn = make_domain_agent_node("consumidor", CONSUMER_AGENT_PROMPT)
privacy_agent_node: DomainNodeFn = make_domain_agent_node("privacidad", PRIVACY_AGENT_PROMPT)
