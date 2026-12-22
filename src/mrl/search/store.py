"""The Qdrant collection: one point per chunk, with its text and vector."""

from __future__ import annotations

import uuid
import warnings
from collections.abc import Iterator
from dataclasses import asdict, fields
from pathlib import Path

from qdrant_client import QdrantClient, models

from mrl.config import Settings
from mrl.parse.chunk import Chunk, read_jsonl
from mrl.search.embed import DENSE_DIM, Embedder

COLLECTION = "filings"
_CHUNK_FIELDS = {f.name for f in fields(Chunk)}


# The embedded database filters by scanning; only a server uses payload indexes.
warnings.filterwarnings("ignore", message="Payload indexes have no effect in the local Qdrant")


def connect(settings: Settings) -> QdrantClient:
    if settings.qdrant_url:
        return QdrantClient(url=settings.qdrant_url, timeout=60)
    settings.qdrant_dir.mkdir(parents=True, exist_ok=True)
    return QdrantClient(path=str(settings.qdrant_dir))


def create_collection(client: QdrantClient) -> None:
    if client.collection_exists(COLLECTION):
        return
    client.create_collection(
        COLLECTION,
        vectors_config=models.VectorParams(size=DENSE_DIM, distance=models.Distance.COSINE),
    )
    for name in ("accession", "ticker", "fiscal_period", "kind"):
        client.create_payload_index(COLLECTION, name, models.PayloadSchemaType.KEYWORD)
    client.create_payload_index(COLLECTION, "fiscal_year", models.PayloadSchemaType.INTEGER)


def index_filing(client: QdrantClient, embedder: Embedder, path: Path) -> int:
    """Embed one filing's chunks and replace whatever the index held for it."""
    chunks = _unique(read_jsonl(path))
    accession = path.stem
    client.delete(COLLECTION, points_selector=models.FilterSelector(filter=by_accession([accession])))
    if not chunks:
        return 0
    texts = [c.embedding_text() for c in chunks]
    dense = embedder.dense_cached(texts, f"{chunks[0].ticker}/{accession}")
    client.upload_points(COLLECTION, points=[
        models.PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, c.chunk_id)), vector=v.tolist(),
                           payload=asdict(c))
        for c, v in zip(chunks, dense, strict=True)
    ], batch_size=256, wait=True)
    return len(chunks)


def _unique(chunks: Iterator[Chunk]) -> list[Chunk]:
    """Drop repeats of the same text in a filing (certifications, notices)."""
    seen: set[str] = set()
    out = []
    for c in chunks:
        if c.text not in seen:
            seen.add(c.text)
            out.append(c)
    return out


def by_accession(accessions: list[str]) -> models.Filter:
    return models.Filter(must=[models.FieldCondition(
        key="accession", match=models.MatchAny(any=accessions))])


def to_chunk(payload: dict) -> Chunk:
    return Chunk(**{k: v for k, v in payload.items() if k in _CHUNK_FIELDS})
