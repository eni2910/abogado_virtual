import logging

from fastapi import APIRouter, Form, Header, HTTPException, Request
from fastapi.responses import Response

from app.services.auth_service import (
    clean_phone,
    hash_phone,
    increment_message_count,
    is_registered,
    register_user,
)
from app.services.session_service import add_message, get_history
from app.services.twilio_service import send_whatsapp_message, validate_twilio_signature

logger = logging.getLogger(__name__)

router = APIRouter()

WELCOME_MESSAGE = (
    "¡Hola! Soy tu asistente legal virtual. "
    "Puedo ayudarte con consultas sobre legislación mexicana "
    "(tránsito, derecho civil, laboral, protección al consumidor y más). "
    "Escríbeme tu pregunta y haré lo posible por orientarte."
)
ERROR_MESSAGE = (
    "Lo siento, ocurrió un error al procesar tu mensaje. "
    "Por favor, intenta de nuevo en unos momentos."
)

# Respondemos con un TwiML vacío porque la respuesta real se manda por la API de Twilio.
EMPTY_TWIML = '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'


@router.post("/webhook")
async def twilio_webhook(
    request: Request,
    Body: str = Form(""),
    From: str = Form(""),
    To: str = Form(""),
    x_twilio_signature: str = Header("", alias="X-Twilio-Signature"),
):
    """Procesa los mensajes de WhatsApp que llegan desde Twilio."""

    # Primero validamos que el webhook sí venga de Twilio.
    form_data = await request.form()
    params = {k: v for k, v in form_data.items()}
    request_url = str(request.url)

    if not validate_twilio_signature(request_url, params, x_twilio_signature):
        logger.warning("La firma de Twilio no es válida para %s", From)
        raise HTTPException(status_code=403, detail="Firma no válida")

    if not Body.strip():
        return Response(content=EMPTY_TWIML, media_type="application/xml")

    # Normalizamos el teléfono para usarlo siempre con el mismo formato.
    try:
        phone = clean_phone(From)
        phone_hash = hash_phone(phone)
    except ValueError:
        logger.error("No se pudo extraer el teléfono desde From=%s", From)
        return Response(content=EMPTY_TWIML, media_type="application/xml")

    db = request.app.state.db

    # Si es la primera vez que escribe, lo registramos y mandamos la bienvenida.
    try:
        registered = await is_registered(phone_hash, db)
        if not registered:
            await register_user(phone_hash, db)
            send_whatsapp_message(phone, WELCOME_MESSAGE)
    except Exception:
        logger.exception("Falló la validación de registro para %s...", phone_hash[:12])

    history = get_history(phone_hash)
    message = Body.strip()
    add_message(phone_hash, "human", message)

    try:
        from app.agents.graph import get_agent_response

        response_text = await get_agent_response(phone_hash, message, history)
    except ImportError:
        logger.warning("El módulo del agente todavía no está listo; se enviará una respuesta temporal")
        response_text = (
            "El sistema de asistencia legal se está configurando. "
            "Por favor, intenta de nuevo en unos minutos."
        )
    except Exception:
        logger.exception("El agente falló al responder a %s...", phone_hash[:12])
        response_text = ERROR_MESSAGE

    # Guardamos la respuesta solo si también logramos enviarla por WhatsApp.
    try:
        send_whatsapp_message(phone, response_text)
        add_message(phone_hash, "ai", response_text)
    except Exception:
        logger.exception("No se pudo enviar la respuesta a %s...", phone_hash[:12])

    try:
        await increment_message_count(phone_hash, db)
    except Exception:
        logger.exception("No se pudo incrementar el contador de mensajes para %s...", phone_hash[:12])

    return Response(content=EMPTY_TWIML, media_type="application/xml")
