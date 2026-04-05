#!/usr/bin/env python3
"""Carga PDFs legales en MongoDB Atlas junto con sus embeddings.

Uso:
    python scripts/ingest.py --docs-dir "documentos_entrenamiento"
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
import time
from pathlib import Path

import pdfplumber
from openai import OpenAI
from pymongo import MongoClient
from tenacity import retry, stop_after_attempt, wait_exponential

_SCRIPT_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _SCRIPT_DIR.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from app.config import get_settings  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

CHUNK_SIZE = 800
CHUNK_OVERLAP = 150
EMBED_BATCH_SIZE = 100
MONGO_BATCH_SIZE = 50

ARTICLE_RE = re.compile(r"Art[íi]culo\s+(\d+[\w\-]*)", re.IGNORECASE)
CHAPTER_RE = re.compile(
    r"Cap[íi]tulo\s+([IVXLCDM]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+)*)",
    re.IGNORECASE,
)

DOMAIN_RULES: list[tuple[str, re.Pattern]] = [
    ("transito", re.compile(r"^REGLAMENTO DE TRANSITO|^LEY DE CAMINOS", re.IGNORECASE)),
    (
        "civil",
        re.compile(
            r"^CODIGO CIVIL|^CODIGO DE PROCEDIMIENTOS CIVILES|"
            r"^CODIGO NACIONAL DE PROCEDIMIENTOS CIVILES|"
            r"^CODIGO PENAL FEDERAL|^CODIGO FEDERAL DE PROCEDIMIENTOS CIVILES|"
            r"^CÓDIGO CIVIL",
            re.IGNORECASE,
        ),
    ),
    ("laboral", re.compile(r"^LEY FEDERAL DEL TRABAJO", re.IGNORECASE)),
    (
        "consumidor",
        re.compile(
            r"^LEY FEDERAL DE PROTECCION AL CONSUMIDOR|"
            r"^REGLAMENTO DE LA LEY FEDERAL DE PROTECCION AL CONSUMIDOR",
            re.IGNORECASE,
        ),
    ),
    ("privacidad", re.compile(r"PROTECCION DE DATOS", re.IGNORECASE)),
]


def classify_domain(filename: str) -> str:
    stem = Path(filename).stem
    for domain, pattern in DOMAIN_RULES:
        if pattern.search(stem):
            return domain
    return "general"


def extract_text_from_pdf(pdf_path: Path) -> list[tuple[int, str]]:
    """Devuelve una lista de tuplas con número de página y texto extraído."""
    pages: list[tuple[int, str]] = []
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page_number, page in enumerate(pdf.pages, start=1):
                text = page.extract_text() or ""
                if text.strip():
                    pages.append((page_number, text))
    except Exception:
        logger.exception("No se pudo leer el PDF: %s", pdf_path.name)
    return pages


def chunk_text(
    pages: list[tuple[int, str]],
    chunk_size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
) -> list[dict]:
    chunks: list[dict] = []
    current_article = ""
    current_chapter = ""

    for page_num, page_text in pages:
        paragraphs = [paragraph.strip() for paragraph in page_text.split("\n\n") if paragraph.strip()]
        if not paragraphs:
            paragraphs = [page_text.strip()]

        buffer = ""
        for paragraph in paragraphs:
            # Vamos arrastrando artículo y capítulo para que cada chunk salga bien etiquetado.
            article_match = ARTICLE_RE.search(paragraph)
            if article_match:
                current_article = f"Artículo {article_match.group(1)}"

            chapter_match = CHAPTER_RE.search(paragraph)
            if chapter_match:
                current_chapter = f"Capítulo {chapter_match.group(1).strip()}"

            # Si ya se pasó del tamaño, soltamos el bloque actual y seguimos.
            if buffer and len(buffer) + len(paragraph) + 1 > chunk_size:
                chunks.append(
                    {
                        "text": buffer.strip(),
                        "page": page_num,
                        "article": current_article,
                        "chapter": current_chapter,
                    }
                )

                # Dejamos un poco de traslape para no cortar ideas demasiado brusco.
                if overlap > 0 and len(buffer) > overlap:
                    buffer = buffer[-overlap:]
                else:
                    buffer = ""

            buffer = f"{buffer} {paragraph}".strip() if buffer else paragraph

            # Si un párrafo él solo es enorme, lo partimos en trozos más manejables.
            while len(buffer) > chunk_size:
                # Buscamos un espacio cercano al límite para no rebanar palabras.
                split_at = buffer.rfind(" ", 0, chunk_size)
                if split_at == -1:
                    split_at = chunk_size

                chunks.append(
                    {
                        "text": buffer[:split_at].strip(),
                        "page": page_num,
                        "article": current_article,
                        "chapter": current_chapter,
                    }
                )
                buffer = buffer[split_at - overlap:].strip() if overlap else buffer[split_at:].strip()

        # Lo que quedó pendiente en la página también se guarda.
        if buffer.strip():
            chunks.append(
                {
                    "text": buffer.strip(),
                    "page": page_num,
                    "article": current_article,
                    "chapter": current_chapter,
                }
            )

    return chunks


@retry(
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=1, min=2, max=30),
    reraise=True,
)
def _embed_batch(client: OpenAI, texts: list[str], model: str, dimensions: int) -> list[list[float]]:
    response = client.embeddings.create(input=texts, model=model, dimensions=dimensions)
    return [item.embedding for item in response.data]


def generate_embeddings(
    chunks: list[dict],
    client: OpenAI,
    model: str,
    dimensions: int,
) -> list[dict]:
    total = len(chunks)
    for start in range(0, total, EMBED_BATCH_SIZE):
        end = min(start + EMBED_BATCH_SIZE, total)
        batch_texts = [chunk["text"] for chunk in chunks[start:end]]
        embeddings = _embed_batch(client, batch_texts, model, dimensions)
        for chunk, embedding in zip(chunks[start:end], embeddings):
            chunk["embedding"] = embedding
        logger.info(
            "  Embeddings generados: %d / %d fragmentos",
            min(end, total),
            total,
        )
    return chunks


def upload_to_mongo(chunks: list[dict], collection) -> int:
    """Inserta los fragmentos en MongoDB por lotes y devuelve el total cargado."""
    inserted = 0
    for start in range(0, len(chunks), MONGO_BATCH_SIZE):
        batch = chunks[start : start + MONGO_BATCH_SIZE]
        result = collection.insert_many(batch)
        inserted += len(result.inserted_ids)
        logger.info(
            "  MongoDB: %d / %d cargados",
            inserted,
            len(chunks),
        )
    return inserted


def main() -> None:
    parser = argparse.ArgumentParser(description="Carga PDFs legales en MongoDB.")
    parser.add_argument(
        "--docs-dir",
        type=str,
        required=True,
        help="Ruta de la carpeta que contiene los archivos PDF",
    )
    args = parser.parse_args()

    docs_dir = Path(args.docs_dir).resolve()
    if not docs_dir.is_dir():
        logger.error("No se encontró la carpeta: %s", docs_dir)
        sys.exit(1)

    pdf_files = sorted(docs_dir.glob("*.pdf"))
    if not pdf_files:
        logger.error("No se encontraron archivos PDF en %s", docs_dir)
        sys.exit(1)

    logger.info("Se encontraron %d archivos PDF en %s", len(pdf_files), docs_dir)

    settings = get_settings()
    openai_client = OpenAI(api_key=settings.openai_api_key)
    mongo_client = MongoClient(settings.mongodb_uri)
    collection = mongo_client[settings.mongodb_db_name][settings.mongodb_collection_docs]

    total_chunks = 0
    total_uploaded = 0
    start_time = time.time()

    for index, pdf_path in enumerate(pdf_files, start=1):
        filename = pdf_path.name
        domain = classify_domain(filename)
        logger.info(
            "[%d/%d] Procesando: %s  (dominio=%s)",
            index,
            len(pdf_files),
            filename,
            domain,
        )

        pages = extract_text_from_pdf(pdf_path)
        if not pages:
            logger.warning("  No se extrajo texto; se omite.")
            continue
        logger.info("  Se extrajeron %d páginas", len(pages))

        chunks = chunk_text(pages)
        if not chunks:
            logger.warning("  No se generaron fragmentos; se omite.")
            continue

        for chunk in chunks:
            chunk["source"] = filename
            chunk["domain"] = domain

        logger.info("  Se generaron %d fragmentos", len(chunks))

        try:
            generate_embeddings(
                chunks,
                openai_client,
                settings.openai_embedding_model,
                settings.openai_embedding_dimensions,
            )
        except Exception:
            logger.exception("  Falló la generación de embeddings; se omite %s", filename)
            continue

        try:
            uploaded = upload_to_mongo(chunks, collection)
            total_uploaded += uploaded
        except Exception:
            logger.exception("  Falló la carga a MongoDB; se omite %s", filename)
            continue

        total_chunks += len(chunks)

    elapsed = time.time() - start_time
    logger.info("=" * 60)
    logger.info("Carga terminada en %.1f s", elapsed)
    logger.info("Total de fragmentos procesados: %d", total_chunks)
    logger.info("Total de documentos cargados: %d", total_uploaded)


if __name__ == "__main__":
    main()
