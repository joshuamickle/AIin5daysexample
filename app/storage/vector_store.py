"""Persistent SQLite vector store for curated synthetic destination guides.

Computes normalized TF-IDF vectors persisted in SQLite so retrieval survives
process restarts without requiring external cloud infrastructure locally. When
``VERTEX_SEARCH_DATASTORE_ID`` is configured in GCP, the store also supports
delegating retrieval to Vertex AI Search (Discovery Engine).
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class GuideDocument:
    """Curated destination guide record persisted in the vector store."""

    guide_id: str
    city: str
    category: str
    title: str
    summary: str
    tags: tuple[str, ...]
    estimated_cost_usd: float


@dataclass(frozen=True)
class ScoredGuide:
    """Search result pairing a ``GuideDocument`` with cosine similarity score."""

    document: GuideDocument
    score: float


def _tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


def _cosine_similarity(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    common_keys = set(vec_a.keys()) & set(vec_b.keys())
    if not common_keys:
        return 0.0
    dot = sum(vec_a[k] * vec_b[k] for k in common_keys)
    norm_a = math.sqrt(sum(v * v for v in vec_a.values()))
    norm_b = math.sqrt(sum(v * v for v in vec_b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return round(min(1.0, max(0.0, dot / (norm_a * norm_b))), 4)


class PersistentDestinationVectorStore:
    """SQLite-backed persistent vector store with optional Vertex AI Search adapter."""

    def __init__(
        self,
        db_path: str,
        *,
        vertex_search_datastore_id: str | None = None,
    ) -> None:
        self.db_path = db_path
        self.vertex_search_datastore_id = vertex_search_datastore_id
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS destination_guides (
                    guide_id TEXT PRIMARY KEY,
                    city TEXT NOT NULL,
                    city_lower TEXT NOT NULL,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    estimated_cost_usd REAL NOT NULL,
                    embedding_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_guides_city ON destination_guides(city_lower)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS corpus_idf (
                    term TEXT PRIMARY KEY,
                    idf REAL NOT NULL
                )
                """
            )
            conn.commit()

    def count_documents(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM destination_guides").fetchone()
            return int(row["cnt"]) if row else 0

    def upsert_documents(self, documents: list[GuideDocument]) -> int:
        """Index documents with normalized TF-IDF embeddings into SQLite."""
        if not documents:
            return 0

        tokenized_docs: list[tuple[GuideDocument, Counter[str]]] = []
        doc_freq: Counter[str] = Counter()
        for doc in documents:
            full_text = f"{doc.city} {doc.category} {doc.title} {doc.summary} {' '.join(doc.tags)}"
            counts = Counter(_tokenize(full_text))
            tokenized_docs.append((doc, counts))
            for term in counts:
                doc_freq[term] += 1

        total_docs = max(len(documents), 1)
        idf_map = {
            term: math.log((1.0 + total_docs) / (1.0 + freq)) + 1.0
            for term, freq in doc_freq.items()
        }

        with self._connect() as conn:
            conn.execute("DELETE FROM corpus_idf")
            conn.executemany(
                "INSERT INTO corpus_idf(term, idf) VALUES (?, ?)",
                list(idf_map.items()),
            )
            for doc, counts in tokenized_docs:
                total_terms = max(sum(counts.values()), 1)
                vector = {
                    term: (count / total_terms) * idf_map.get(term, 1.0)
                    for term, count in counts.items()
                }
                conn.execute(
                    """
                    INSERT OR REPLACE INTO destination_guides (
                        guide_id, city, city_lower, category, title, summary,
                        tags_json, estimated_cost_usd, embedding_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        doc.guide_id,
                        doc.city,
                        doc.city.lower(),
                        doc.category,
                        doc.title,
                        doc.summary,
                        json.dumps(list(doc.tags)),
                        doc.estimated_cost_usd,
                        json.dumps(vector),
                    ),
                )
            conn.commit()
        return len(documents)

    def _query_vertex_ai_search(
        self, city: str, interests_query: str, top_k: int
    ) -> list[ScoredGuide] | None:
        """Query Vertex AI Search when a Discovery Engine datastore is configured."""
        if not self.vertex_search_datastore_id:
            return None
        try:
            from google.cloud import discoveryengine_v1 as discoveryengine  # type: ignore[import-not-found]

            client = discoveryengine.SearchServiceClient()
            serving_config = f"{self.vertex_search_datastore_id}/servingConfigs/default_search"
            request = discoveryengine.SearchRequest(
                serving_config=serving_config,
                query=f"{city} {interests_query}",
                page_size=top_k,
            )
            response = client.search(request=request)
            results: list[ScoredGuide] = []
            for idx, item in enumerate(response.results):
                struct_data = dict(item.document.struct_data)
                doc = GuideDocument(
                    guide_id=str(struct_data.get("guide_id", item.document.id)),
                    city=str(struct_data.get("city", city)),
                    category=str(struct_data.get("category", "curated")),
                    title=str(struct_data.get("title", "Curated Guide")),
                    summary=str(struct_data.get("summary", "")),
                    tags=tuple(struct_data.get("tags", [])),
                    estimated_cost_usd=float(struct_data.get("estimated_cost_usd", 0.0)),
                )
                results.append(ScoredGuide(document=doc, score=round(max(0.5, 1.0 - idx * 0.08), 4)))
            return results
        except Exception:
            return None

    def search(
        self,
        *,
        city: str,
        interests_query: str,
        top_k: int = 3,
    ) -> tuple[str, list[ScoredGuide]]:
        """Retrieve top-k guides matching city and semantic interest vector."""
        vertex_hits = self._query_vertex_ai_search(city, interests_query, top_k)
        if vertex_hits is not None:
            return "vertex_ai_search", vertex_hits

        with self._connect() as conn:
            idf_rows = conn.execute("SELECT term, idf FROM corpus_idf").fetchall()
            idf_map = {row["term"]: float(row["idf"]) for row in idf_rows}
            rows = conn.execute(
                "SELECT * FROM destination_guides WHERE city_lower = ?",
                (city.strip().lower(),),
            ).fetchall()

        if not rows:
            return "sqlite_vector_store", []

        query_tokens = Counter(_tokenize(f"{city} {interests_query}"))
        total_q = max(sum(query_tokens.values()), 1)
        query_vec = {
            term: (count / total_q) * idf_map.get(term, 1.5)
            for term, count in query_tokens.items()
        }

        scored: list[ScoredGuide] = []
        for row in rows:
            embedding = json.loads(row["embedding_json"])
            score = _cosine_similarity(query_vec, embedding)
            # Small deterministic baseline for city-matched records so top_k is always helpful.
            boosted_score = round(min(1.0, max(score, 0.15)), 4)
            doc = GuideDocument(
                guide_id=row["guide_id"],
                city=row["city"],
                category=row["category"],
                title=row["title"],
                summary=row["summary"],
                tags=tuple(json.loads(row["tags_json"])),
                estimated_cost_usd=float(row["estimated_cost_usd"]),
            )
            scored.append(ScoredGuide(document=doc, score=boosted_score))

        scored.sort(key=lambda item: (-item.score, item.document.guide_id))
        return "sqlite_vector_store", scored[:top_k]

    def list_supported_cities(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT city FROM destination_guides ORDER BY city"
            ).fetchall()
            return [str(row["city"]) for row in rows]


_DEFAULT_VECTOR_STORE: PersistentDestinationVectorStore | None = None


def get_destination_vector_store(
    *,
    db_path: str | None = None,
    seed_documents: list[GuideDocument] | None = None,
) -> PersistentDestinationVectorStore:
    """Return a seeded, persistent ``PersistentDestinationVectorStore`` instance."""
    global _DEFAULT_VECTOR_STORE
    if db_path is not None:
        store = PersistentDestinationVectorStore(db_path=db_path)
        if seed_documents and store.count_documents() == 0:
            store.upsert_documents(seed_documents)
        return store

    if _DEFAULT_VECTOR_STORE is None:
        from app.config import load_settings
        from app.tools.catalog_data import SYNTHETIC_DESTINATION_GUIDES

        settings = load_settings()
        os.makedirs(settings.storage.data_dir, exist_ok=True)
        store = PersistentDestinationVectorStore(
            db_path=settings.storage.vector_db_path,
            vertex_search_datastore_id=settings.storage.vertex_search_datastore_id,
        )
        if store.count_documents() == 0:
            store.upsert_documents(seed_documents or SYNTHETIC_DESTINATION_GUIDES)
        _DEFAULT_VECTOR_STORE = store
    return _DEFAULT_VECTOR_STORE
