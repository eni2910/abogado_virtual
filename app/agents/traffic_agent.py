"""Nodo especialista en tránsito."""

from __future__ import annotations

import logging

from langchain_openai import ChatOpenAI

from app.agents.prompts import DISCLAIMER, TRAFFIC_AGENT_PROMPT
from app.agents.state import AgentState
from app.config import get_settings

logger = logging.getLogger(__name__)

try:
    from app.rag.retriever import similarity_search as _similarity_search
except Exception:  # noqa: BLE001
    logger.warning("El recuperador RAG no está disponible; el agente de tránsito responderá sin contexto")

    async def _similarity_search(query: str, domain: str | None = None, k: int | None = None) -> list[dict]:  # type: ignore[misc]
        return []


def _format_context(docs: list[dict]) -> str:
    """Convierte los documentos recuperados en un bloque legible de contexto legal."""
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


async def traffic_agent_node(state: AgentState) -> dict:
    settings = get_settings()
    last_message = state["messages"][-1]

    # Recuperamos primero lo más cercano a la consulta dentro del dominio de tránsito.
    try:
        docs = await _similarity_search(
            query=last_message.content,
            domain="transito",
            k=settings.rag_top_k,
        )
    except Exception:
        logger.exception("La recuperación RAG falló en el agente de tránsito")
        docs = []

    context = _format_context(docs)

    # Mezclamos contexto legal e historial para que la respuesta no pierda el hilo.
    system_msg = (
        f"{TRAFFIC_AGENT_PROMPT}\n\n"
        f"CONTEXTO LEGAL:\n{context}\n\n"
        f"AVISO:\n{DISCLAIMER}"
    )

    chat_messages = [{"role": "system", "content": system_msg}]
    for msg in state["messages"]:
        role = "user" if msg.type == "human" else "assistant"
        chat_messages.append({"role": role, "content": msg.content})

    # Con eso listo, pedimos una respuesta final al modelo.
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
