"""Nodo supervisor que clasifica el dominio legal de la consulta."""

from __future__ import annotations

import logging

from langchain_openai import ChatOpenAI

from app.agents.prompts import SUPERVISOR_PROMPT
from app.agents.state import AgentState
from app.config import get_settings

logger = logging.getLogger(__name__)

_VALID_DOMAINS = frozenset(
    {"transito", "civil", "laboral", "consumidor", "privacidad", "fuera_de_dominio"}
)


async def supervisor_node(state: AgentState) -> dict:
    """Clasifica el último mensaje del usuario dentro de un dominio legal."""
    settings = get_settings()

    llm = ChatOpenAI(
        model=settings.openai_chat_model,
        temperature=0.0,
        api_key=settings.openai_api_key,
    )

    last_message = state["messages"][-1]

    response = await llm.ainvoke(
        [
            {"role": "system", "content": SUPERVISOR_PROMPT},
            {"role": "user", "content": last_message.content},
        ]
    )

    domain = response.content.strip().lower().replace(" ", "_")

    if domain not in _VALID_DOMAINS:
        logger.warning("El supervisor devolvió un dominio desconocido %r; se usará fuera_de_dominio", domain)
        domain = "fuera_de_dominio"

    logger.info("El supervisor clasificó la consulta como dominio=%s", domain)
    return {"domain": domain}
