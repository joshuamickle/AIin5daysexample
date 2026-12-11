"""Persistent cross-session long-term memory service for TripPilot Concierge.

Provides:
- ``PersistentSqliteMemoryService`` implementing ADK's ``BaseMemoryService``
  interface with SQLite durability and active PII scrubbing prior to storage.
- ``create_memory_service`` factory selecting ``VertexAiMemoryBankService`` when
  deployed on Vertex AI Agent Engine, or ``PersistentSqliteMemoryService`` locally.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.observability.logging import get_logger, log_structured_event
from app.security.pii_redactor import PIIRedactor, get_pii_redactor

logger = get_logger("storage.memory_service")

TOKEN_RE = re.compile(r"[a-z0-9]+")


def _extract_text_from_event(event: Any) -> str:
    content = getattr(event, "content", None)
    parts = getattr(content, "parts", None) if content is not None else None
    if not parts:
        return ""
    chunks: list[str] = []
    for part in parts:
        text = getattr(part, "text", None)
        if text:
            chunks.append(str(text))
    return " ".join(chunks).strip()


class SqliteMemoryRepository:
    """Pure-SQLite durable memory store with PII scrubbing and token ranking."""

    def __init__(self, db_path: str, *, redactor: PIIRedactor | None = None) -> None:
        self.db_path = db_path
        self._redactor = redactor
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @property
    def redactor(self) -> PIIRedactor:
        return self._redactor or get_pii_redactor()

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
                CREATE TABLE IF NOT EXISTS long_term_memories (
                    memory_id TEXT PRIMARY KEY,
                    app_name TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    author TEXT NOT NULL,
                    content_text TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_memories_scope
                ON long_term_memories(app_name, user_id)
                """
            )
            conn.commit()

    def store_record(
        self,
        *,
        app_name: str,
        user_id: str,
        text: str,
        author: str = "memory_consolidator",
        custom_metadata: Mapping[str, Any] | None = None,
        memory_id: str | None = None,
    ) -> str:
        """Persist a single PII-scrubbed memory entry."""
        scrubbed_text = self.redactor.redact_text(text).strip()
        scrubbed_meta = self.redactor.redact_data(dict(custom_metadata or {}))
        record_id = memory_id or f"mem-{uuid.uuid4().hex[:12]}"
        created_at = dt.datetime.now(dt.timezone.utc).isoformat()

        with self._connect() as conn:
            # Avoid exact duplicate memories for the same traveler.
            existing = conn.execute(
                """
                SELECT memory_id FROM long_term_memories
                WHERE app_name = ? AND user_id = ? AND content_text = ?
                """,
                (app_name, user_id, scrubbed_text),
            ).fetchone()
            if existing is not None:
                return str(existing["memory_id"])

            conn.execute(
                """
                INSERT INTO long_term_memories (
                    memory_id, app_name, user_id, author, content_text,
                    metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record_id,
                    app_name,
                    user_id,
                    author,
                    scrubbed_text,
                    json.dumps(scrubbed_meta),
                    created_at,
                ),
            )
            conn.commit()
        return record_id

    def search_records(
        self,
        *,
        app_name: str,
        user_id: str,
        query: str,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Retrieve relevant memories for ``(app_name, user_id)``."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM long_term_memories
                WHERE app_name = ? AND user_id = ?
                ORDER BY created_at DESC
                LIMIT 100
                """,
                (app_name, user_id),
            ).fetchall()

        query_terms = set(TOKEN_RE.findall(query.lower()))
        scored: list[tuple[float, dict[str, Any]]] = []
        for row in rows:
            text_terms = set(TOKEN_RE.findall(row["content_text"].lower()))
            overlap = len(query_terms & text_terms)
            score = (overlap / max(len(query_terms), 1)) if query_terms else 0.5
            record = {
                "memory_id": row["memory_id"],
                "author": row["author"],
                "content_text": row["content_text"],
                "custom_metadata": json.loads(row["metadata_json"]),
                "created_at": row["created_at"],
            }
            if not query_terms or overlap > 0 or record["custom_metadata"].get("kind") == "traveler_profile":
                scored.append((score, record))

        scored.sort(key=lambda item: (-item[0], item[1]["created_at"]), reverse=False)
        return [item[1] for item in scored[:limit]]

    def delete_record(self, *, app_name: str, user_id: str, memory_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                DELETE FROM long_term_memories
                WHERE app_name = ? AND user_id = ? AND memory_id = ?
                """,
                (app_name, user_id, memory_id),
            )
            conn.commit()


try:
    from google.adk.memory.base_memory_service import (  # type: ignore[import-not-found]
        BaseMemoryService,
        SearchMemoryResponse,
    )
    from google.adk.memory.memory_entry import MemoryEntry  # type: ignore[import-not-found]
    from google.genai import types as genai_types  # type: ignore[import-not-found]

    class PersistentSqliteMemoryService(BaseMemoryService):
        """ADK ``BaseMemoryService`` backed by durable SQLite with active PII scrubbing."""

        def __init__(
            self,
            db_path: str,
            *,
            redactor: PIIRedactor | None = None,
        ) -> None:
            self._repo = SqliteMemoryRepository(db_path=db_path, redactor=redactor)

        async def add_session_to_memory(self, session: Any) -> None:
            events = getattr(session, "events", []) or []
            await self.add_events_to_memory(
                app_name=session.app_name,
                user_id=session.user_id,
                events=events,
                session_id=session.id,
            )

        async def add_events_to_memory(
            self,
            *,
            app_name: str,
            user_id: str,
            events: Sequence[Any],
            session_id: str | None = None,
            custom_metadata: Mapping[str, object] | None = None,
        ) -> None:
            stored = 0
            for event in events:
                text = _extract_text_from_event(event)
                if not text:
                    continue
                meta = dict(custom_metadata or {})
                if session_id:
                    meta["session_id"] = session_id
                self._repo.store_record(
                    app_name=app_name,
                    user_id=user_id,
                    text=text,
                    author=getattr(event, "author", "user") or "user",
                    custom_metadata=meta,
                )
                stored += 1
            log_structured_event(
                logger,
                "memory_events_persisted",
                "Persisted scrubbed session events into SQLite long-term memory.",
                app_name=app_name,
                user_id=user_id,
                session_id=session_id,
                stored_entries=stored,
            )

        async def add_memory(
            self,
            *,
            app_name: str,
            user_id: str,
            memories: Sequence[MemoryEntry],
            custom_metadata: Mapping[str, object] | None = None,
        ) -> None:
            for item in memories:
                parts = getattr(item.content, "parts", None) or []
                text = " ".join(p.text for p in parts if getattr(p, "text", None)).strip()
                if not text:
                    continue
                merged_meta = dict(custom_metadata or {})
                merged_meta.update(item.custom_metadata or {})
                self._repo.store_record(
                    app_name=app_name,
                    user_id=user_id,
                    text=text,
                    author=item.author or "memory_consolidator",
                    custom_metadata=merged_meta,
                    memory_id=item.id,
                )

        async def search_memory(
            self,
            *,
            app_name: str,
            user_id: str,
            query: str,
        ) -> SearchMemoryResponse:
            records = self._repo.search_records(
                app_name=app_name, user_id=user_id, query=query
            )
            entries = [
                MemoryEntry(
                    id=rec["memory_id"],
                    author=rec["author"],
                    timestamp=rec["created_at"],
                    custom_metadata=rec["custom_metadata"],
                    content=genai_types.Content(
                        role="user",
                        parts=[genai_types.Part(text=rec["content_text"])],
                    ),
                )
                for rec in records
            ]
            return SearchMemoryResponse(memories=entries)

        async def delete_memory(
            self,
            *,
            app_name: str,
            user_id: str,
            memory_id: str | None = None,
        ) -> None:
            if memory_id:
                self._repo.delete_record(
                    app_name=app_name, user_id=user_id, memory_id=memory_id
                )

except ImportError:  # pragma: no cover - allows stdlib-only unit testing of repository
    PersistentSqliteMemoryService = None  # type: ignore[assignment,misc]


def create_memory_service() -> Any:
    """Create Vertex AI Memory Bank in GCP or persistent SQLite memory locally."""
    from app.config import load_settings

    settings = load_settings()
    if settings.storage.agent_engine_id and settings.gcp_project_id:
        from google.adk.memory.vertex_ai_memory_bank_service import (  # type: ignore[import-not-found]
            VertexAiMemoryBankService,
        )

        log_structured_event(
            logger,
            "memory_service_initialized",
            "Using VertexAiMemoryBankService for managed cross-session memory.",
            backend="vertex_ai_memory_bank",
            project=settings.gcp_project_id,
            location=settings.gcp_location,
        )
        return VertexAiMemoryBankService(
            project=settings.gcp_project_id,
            location=settings.gcp_location,
            agent_engine_id=settings.storage.agent_engine_id,
        )

    if PersistentSqliteMemoryService is None:
        raise RuntimeError(
            "google-adk is required to instantiate PersistentSqliteMemoryService."
        )

    log_structured_event(
        logger,
        "memory_service_initialized",
        "Using PersistentSqliteMemoryService for durable local cross-session memory.",
        backend="sqlite_persistent_memory",
        db_path=settings.storage.memory_db_path,
    )
    return PersistentSqliteMemoryService(db_path=settings.storage.memory_db_path)
