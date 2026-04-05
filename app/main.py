import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient

from app.config import get_settings
from app.routers.webhook import router as webhook_router
from app.services.session_service import clear_expired_sessions

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def _session_cleanup_loop(interval: int = 300):
    """Cada cierto tiempo limpia las sesiones que ya caducaron."""
    while True:
        await asyncio.sleep(interval)
        try:
            clear_expired_sessions()
        except Exception:
            logger.exception("Ocurrió un problema al limpiar las sesiones")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()

    # Dejamos la conexión lista al arrancar para no abrirla en cada petición.
    logger.info("Conectando con MongoDB...")
    client = AsyncIOMotorClient(settings.mongodb_uri)
    app.state.mongo_client = client
    app.state.db = client[settings.mongodb_db_name]
    logger.info("MongoDB conectado. Base de datos activa: %s", settings.mongodb_db_name)

    # Esta tarea corre en segundo plano y va retirando sesiones viejas.
    cleanup_task = asyncio.create_task(_session_cleanup_loop())

    yield

    cleanup_task.cancel()
    try:
        await cleanup_task
    except asyncio.CancelledError:
        pass
    client.close()
    logger.info("La conexión con MongoDB se cerró correctamente")


app = FastAPI(
    title="Abogado Virtual",
    description="Asistente legal virtual por WhatsApp",
    version="0.1.0",
    lifespan=lifespan,
)

# Por ahora queda abierto para desarrollo; si esto va a producción conviene cerrarlo.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(webhook_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
