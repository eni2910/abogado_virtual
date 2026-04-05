import hashlib
import logging
import re
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import get_settings

logger = logging.getLogger(__name__)

_PHONE_RE = re.compile(r"\+?\d+")


def clean_phone(raw_from: str) -> str:
    """Extrae el número desde el campo `From` que manda Twilio."""
    match = _PHONE_RE.search(raw_from)
    if not match:
        raise ValueError(f"No se pudo extraer un número telefónico desde: {raw_from}")
    number = match.group()
    if not number.startswith("+"):
        number = f"+{number}"
    return number


def hash_phone(phone: str) -> str:
    """Devuelve el hash SHA-256 hexadecimal del teléfono limpio."""
    return hashlib.sha256(phone.encode("utf-8")).hexdigest()


async def is_registered(phone_hash: str, db: AsyncIOMotorDatabase) -> bool:
    """Revisa si ya existe un usuario con ese hash en MongoDB."""
    settings = get_settings()
    doc = await db[settings.mongodb_collection_users].find_one(
        {"phone_hash": phone_hash}, {"_id": 1}
    )
    return doc is not None


async def register_user(phone_hash: str, db: AsyncIOMotorDatabase) -> None:
    """Registra un usuario nuevo en MongoDB."""
    settings = get_settings()
    await db[settings.mongodb_collection_users].insert_one(
        {
            "phone_hash": phone_hash,
            "registered_at": datetime.now(timezone.utc),
            "message_count": 0,
        }
    )
    logger.info("Se registró un usuario nuevo: %s...", phone_hash[:12])


async def increment_message_count(phone_hash: str, db: AsyncIOMotorDatabase) -> None:
    """Incrementa el contador de mensajes del usuario."""
    settings = get_settings()
    await db[settings.mongodb_collection_users].update_one(
        {"phone_hash": phone_hash},
        {"$inc": {"message_count": 1}},
    )
