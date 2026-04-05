"""Recuperador RAG apoyado en MongoDB Atlas Vector Search."""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import Any

from langchain_mongodb import MongoDBAtlasVectorSearch
from langchain_openai import OpenAIEmbeddings
from pymongo import MongoClient

from app.config import get_settings

logger = logging.getLogger(__name__)

_client: MongoClient | None = None


def _get_mongo_client() -> MongoClient:
    global _client
    if _client is None:
        settings = get_settings()
        _client = MongoClient(settings.mongodb_uri)
    return _client


def _get_collection():
    settings = get_settings()
    client = _get_mongo_client()
    return client[settings.mongodb_db_name][settings.mongodb_collection_docs]


def _build_embeddings() -> OpenAIEmbeddings:
    settings = get_settings()
    return OpenAIEmbeddings(
        model=settings.openai_embedding_model,
        dimensions=settings.openai_embedding_dimensions,
        openai_api_key=settings.openai_api_key,
    )


def _build_vector_store() -> MongoDBAtlasVectorSearch:
    settings = get_settings()
    return MongoDBAtlasVectorSearch(
        collection=_get_collection(),
        embedding=_build_embeddings(),
        index_name=settings.mongodb_vector_index,
        text_key="text",
        embedding_key="embedding",
    )


def get_retriever(domain_filter: str | None = None):
    """Devuelve un recuperador de LangChain apoyado en MongoDB Atlas Vector Search."""
    settings = get_settings()
    vector_store = _build_vector_store()

    search_kwargs: dict[str, Any] = {"k": settings.rag_top_k}
    if domain_filter:
        search_kwargs["pre_filter"] = {"domain": {"$eq": domain_filter}}

    return vector_store.as_retriever(
        search_type="similarity",
        search_kwargs=search_kwargs,
    )


async def similarity_search(
    query: str,
    domain: str | None = None,
    k: int | None = None,
) -> list[dict]:
    """Ejecuta una búsqueda por similitud y devuelve los resultados con puntaje."""
    settings = get_settings()
    vector_store = _build_vector_store()
    k = k or settings.rag_top_k

    pre_filter: dict[str, Any] | None = None
    if domain:
        pre_filter = {"domain": {"$eq": domain}}

    try:
        # La búsqueda del driver es síncrona; la mandamos a otro hilo para no frenar FastAPI.
        loop = asyncio.get_event_loop()
        sync_search = partial(
            vector_store.similarity_search_with_score,
            query=query,
            k=k,
            pre_filter=pre_filter,
        )
        results = await loop.run_in_executor(None, sync_search)
    except Exception:
        logger.exception("La búsqueda por similitud falló para query=%r domain=%r", query, domain)
        return []

    docs: list[dict] = []
    for doc, score in results:
        if score < settings.rag_score_threshold:
            continue
        meta = doc.metadata
        docs.append(
            {
                "text": doc.page_content,
                "source": meta.get("source", ""),
                "article": meta.get("article", ""),
                "chapter": meta.get("chapter", ""),
                "page": meta.get("page", 0),
                "domain": meta.get("domain", "general"),
                "score": round(float(score), 4),
            }
        )

    return docs
