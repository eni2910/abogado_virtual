import logging
import time
from typing import List

from twilio.base.exceptions import TwilioRestException
from twilio.request_validator import RequestValidator
from twilio.rest import Client

from app.config import get_settings

logger = logging.getLogger(__name__)

# Twilio se pone estricto con mensajes largos en esta ruta; 1600 suele ser el tope seguro.
WHATSAPP_MAX_LENGTH = 1600

# Una pausa corta ayuda a no disparar varias partes demasiado rápido.
SEND_PART_DELAY_SECONDS = 0.25


def _get_client() -> Client:
    settings = get_settings()
    return Client(settings.twilio_account_sid, settings.twilio_auth_token)


def validate_twilio_signature(url: str, params: dict, signature: str) -> bool:
    """Valida que la petición entrante realmente venga de Twilio."""
    settings = get_settings()
    validator = RequestValidator(settings.twilio_auth_token)
    return validator.validate(url, params, signature)


def _split_message(text: str, max_length: int = WHATSAPP_MAX_LENGTH) -> List[str]:
    """
    Parte un mensaje largo en bloques de hasta ``max_length``.

    El corte intenta respetar este orden:
      1) Saltos de párrafo
      2) Saltos de línea
      3) Finales de oración
      4) Último espacio disponible
      5) Corte directo, si no queda otra

    También limpia espacios para no mandar fragmentos vacíos.
    """
    text = (text or "").strip()
    if not text:
        return [""]

    if len(text) <= max_length:
        return [text]

    chunks: List[str] = []
    remaining = text

    while remaining:
        remaining = remaining.lstrip()
        if len(remaining) <= max_length:
            chunks.append(remaining)
            break

        window = remaining[:max_length]

        # Vamos reuniendo puntos de corte razonables dentro de la ventana actual.
        candidates = []

        # Primero intentamos partir por párrafos.
        paragraph_break = window.rfind("\n\n")
        if paragraph_break != -1:
            candidates.append(paragraph_break)

        # Si no alcanza, probamos con saltos de línea simples.
        line_break = window.rfind("\n")
        if line_break != -1:
            candidates.append(line_break)

        # Después buscamos un cierre de frase para que el corte se sienta natural.
        for separator in [". ", "! ", "? ", "。", "！", "？"]:
            sentence_break = window.rfind(separator)
            if sentence_break != -1:
                candidates.append(sentence_break + len(separator) - 1)

        # Como último intento amable, cortamos en el último espacio.
        last_space = window.rfind(" ")
        if last_space != -1:
            candidates.append(last_space)

        # Evitamos mandar bloques demasiado pequeños si encontramos un corte muy temprano.
        cut = max(candidates) if candidates else -1
        min_reasonable = max(200, max_length // 3)
        if cut < min_reasonable:
            cut = max_length

        part = remaining[:cut].rstrip()
        if part:
            chunks.append(part)

        remaining = remaining[cut:]

    # Al final barrimos cualquier fragmento vacío que haya quedado por espacios.
    chunks = [chunk.strip() for chunk in chunks if chunk and chunk.strip()]
    return chunks or [""]


def send_whatsapp_message(to: str, body: str) -> None:
    """Envía un mensaje de WhatsApp por Twilio y lo divide si hace falta."""
    settings = get_settings()
    client = _get_client()
    to_whatsapp = f"whatsapp:{to}" if not to.startswith("whatsapp:") else to

    parts = _split_message(body, WHATSAPP_MAX_LENGTH)
    total = len(parts)

    for index, part in enumerate(parts, start=1):
        try:
            message = client.messages.create(
                body=part,
                from_=settings.twilio_whatsapp_number,
                to=to_whatsapp,
            )
            logger.info("Mensaje de Twilio enviado (parte %d/%d) SID=%s", index, total, message.sid)

            # La pausa corta hace el envío más estable cuando el mensaje sale en varias partes.
            if total > 1 and index < total:
                time.sleep(SEND_PART_DELAY_SECONDS)

        except TwilioRestException as error:
            # Estos códigos ayudan mucho cuando algo falla en Twilio, así que conviene dejarlos visibles.
            logger.exception(
                "Error de Twilio al enviar la parte %d/%d a %s. code=%s status=%s msg=%s",
                index,
                total,
                to_whatsapp,
                getattr(error, "code", None),
                getattr(error, "status", None),
                str(error),
            )
            raise
        except Exception:
            logger.exception(
                "No se pudo enviar la parte %d/%d del mensaje de WhatsApp a %s",
                index,
                total,
                to_whatsapp,
            )
            raise
