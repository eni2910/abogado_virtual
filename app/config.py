from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Credenciales y modelos del proveedor de IA.
    openai_api_key: str
    openai_embedding_model: str = "text-embedding-3-small"
    openai_embedding_dimensions: int = 1536
    openai_chat_model: str = "gpt-4o"
    openai_temperature: float = 0.1

    # Configuración de MongoDB Atlas.
    mongodb_uri: str
    mongodb_db_name: str = "abogado_virtual"
    mongodb_collection_docs: str = "legal_docs"
    mongodb_collection_users: str = "users"
    mongodb_vector_index: str = "legal_docs_index"

    # Datos de Twilio para WhatsApp.
    twilio_account_sid: str
    twilio_auth_token: str
    twilio_whatsapp_number: str  # "+14155238886" Es el número del sandbox

    # Ajustes del recuperador RAG.
    rag_top_k: int = 5
    rag_score_threshold: float = 0.75

    # Configuración general de la aplicación.
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    app_debug: bool = False
    session_ttl_seconds: int = 3600


@lru_cache
def get_settings() -> Settings:
    return Settings()
