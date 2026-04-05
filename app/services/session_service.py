import logging
import time
from dataclasses import dataclass, field

from app.config import get_settings

logger = logging.getLogger(__name__)


@dataclass
class _Session:
    messages: list[dict] = field(default_factory=list)
    last_active: float = field(default_factory=time.time)


# Se queda en memoria para mantener contexto entre mensajes del mismo usuario.
_sessions: dict[str, _Session] = {}


def get_history(phone_hash: str) -> list[dict]:
    """Devuelve el historial de conversación para ese usuario."""
    session = _sessions.get(phone_hash)
    if session is None:
        return []

    ttl = get_settings().session_ttl_seconds
    if time.time() - session.last_active > ttl:
        del _sessions[phone_hash]
        logger.debug("La sesión de %s ya venció", phone_hash[:12])
        return []

    return list(session.messages)


def add_message(phone_hash: str, role: str, content: str) -> None:
    """Agrega un mensaje nuevo al historial de la sesión."""
    if phone_hash not in _sessions:
        _sessions[phone_hash] = _Session()

    session = _sessions[phone_hash]
    session.messages.append({"role": role, "content": content})
    session.last_active = time.time()


def clear_expired_sessions() -> None:
    """Elimina las sesiones que ya superaron su tiempo de vida."""
    ttl = get_settings().session_ttl_seconds
    now = time.time()
    expired = [
        key for key, session in _sessions.items()
        if now - session.last_active > ttl
    ]
    for key in expired:
        del _sessions[key]
    if expired:
        logger.info("Se limpiaron %d sesiones vencidas", len(expired))
