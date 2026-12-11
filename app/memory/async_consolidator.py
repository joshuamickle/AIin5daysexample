"""Non-blocking background memory consolidation worker for TripPilot Concierge.

Expensive memory extraction, PII scrubbing, deduplication, and persistent write
operations execute asynchronously on a background ``asyncio`` worker queue so
user-facing conversation turns return immediately without UI blocking.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.observability.logging import get_logger, log_structured_event
from app.observability.tracing import start_span
from app.security.pii_redactor import PIIRedactor, get_pii_redactor
from app.storage.memory_service import SqliteMemoryRepository

logger = get_logger("memory.async_consolidator")

PREFERENCE_HINT_RE = re.compile(
    r"(?i)\b(vegetarian|vegan|gluten[- ]free|boutique|eco|historic|modern|budget|"
    r"nonstop|economy|business|relaxed|packed|museum|museums|ramen|transit|allerg\w*)\b"
)


@dataclass(frozen=True)
class MemoryConsolidationJob:
    """Unit of background memory work queued after a turn or profile update."""

    job_id: str
    app_name: str
    user_id: str
    raw_texts: tuple[str, ...]
    session: Any = None
    memory_service: Any = None
    custom_metadata: dict[str, Any] = field(default_factory=dict)
    enqueued_at: str = field(
        default_factory=lambda: dt.datetime.now(dt.timezone.utc).isoformat()
    )


class AsyncMemoryConsolidator:
    """Asynchronous background worker for PII-safe memory consolidation."""

    def __init__(
        self,
        *,
        fallback_db_path: str | None = None,
        redactor: PIIRedactor | None = None,
        max_queue_size: int = 256,
    ) -> None:
        self._fallback_db_path = fallback_db_path
        self._redactor = redactor
        self._max_queue_size = max_queue_size
        self._queue: asyncio.Queue[MemoryConsolidationJob] | None = None
        self._worker_task: asyncio.Task[None] | None = None
        self._fallback_repo: SqliteMemoryRepository | None = None
        self.completed_jobs: int = 0
        self.failed_jobs: int = 0

    @property
    def redactor(self) -> PIIRedactor:
        return self._redactor or get_pii_redactor()

    def _get_fallback_repo(self) -> SqliteMemoryRepository:
        if self._fallback_repo is None:
            from app.config import load_settings

            db_path = self._fallback_db_path or load_settings().storage.memory_db_path
            self._fallback_repo = SqliteMemoryRepository(
                db_path=db_path, redactor=self.redactor
            )
        return self._fallback_repo

    def _ensure_worker_started(self) -> asyncio.Queue[MemoryConsolidationJob] | None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None

        if self._queue is None:
            self._queue = asyncio.Queue(maxsize=self._max_queue_size)

        if self._worker_task is None or self._worker_task.done():
            self._worker_task = loop.create_task(
                self._worker_loop(), name="trippilot-async-memory-worker"
            )
        return self._queue

    def enqueue_memory_consolidation(
        self,
        *,
        app_name: str,
        user_id: str,
        raw_texts: list[str] | tuple[str, ...],
        session: Any = None,
        memory_service: Any = None,
        custom_metadata: dict[str, Any] | None = None,
    ) -> str:
        """Schedule memory consolidation asynchronously without blocking the caller."""
        job_id = f"memjob-{uuid.uuid4().hex[:10]}"
        job = MemoryConsolidationJob(
            job_id=job_id,
            app_name=app_name,
            user_id=user_id,
            raw_texts=tuple(t for t in raw_texts if t and t.strip()),
            session=session,
            memory_service=memory_service,
            custom_metadata=dict(custom_metadata or {}),
        )

        queue = self._ensure_worker_started()
        if queue is None:
            # Synchronous fallback only if invoked outside an active event loop.
            self._consolidate_to_sqlite_sync(job)
            self.completed_jobs += 1
            return job_id

        try:
            queue.put_nowait(job)
            log_structured_event(
                logger,
                "memory_consolidation_enqueued",
                "Enqueued background memory consolidation job.",
                job_id=job_id,
                user_id=user_id,
                queue_depth=queue.qsize(),
            )
        except asyncio.QueueFull:
            self.failed_jobs += 1
            log_structured_event(
                logger,
                "memory_consolidation_dropped",
                "Skipped memory consolidation because background queue is full.",
                job_id=job_id,
                user_id=user_id,
            )
        return job_id

    def extract_consolidated_facts(self, raw_texts: SequenceLike) -> list[str]:
        """Scrub PII and distill deduplicated traveler facts/preferences."""
        facts: list[str] = []
        seen: set[str] = set()
        for raw in raw_texts:
            scrubbed = self.redactor.redact_text(raw).strip()
            if not scrubbed:
                continue
            normalized = " ".join(scrubbed.split())
            # Always keep explicit profile lines or messages carrying durable preference signals.
            is_profile = normalized.lower().startswith("traveler preference profile:")
            if is_profile or PREFERENCE_HINT_RE.search(normalized):
                clipped = normalized[:360]
                if clipped not in seen:
                    seen.add(clipped)
                    facts.append(clipped)
        return facts

    def _consolidate_to_sqlite_sync(self, job: MemoryConsolidationJob) -> int:
        facts = self.extract_consolidated_facts(job.raw_texts)
        if not facts:
            return 0
        repo = self._get_fallback_repo()
        for fact in facts:
            repo.store_record(
                app_name=job.app_name,
                user_id=job.user_id,
                text=fact,
                author="async_memory_consolidator",
                custom_metadata={**job.custom_metadata, "job_id": job.job_id},
            )
        return len(facts)

    async def _process_job(self, job: MemoryConsolidationJob) -> None:
        with start_span(
            "trippilot.memory_consolidation",
            attributes={
                "trippilot.memory.job_id": job.job_id,
                "trippilot.user_id": job.user_id,
                "trippilot.memory.input_count": len(job.raw_texts),
            },
        ):
            facts = self.extract_consolidated_facts(job.raw_texts)
            persisted_count = 0

            # 1. Persist consolidated facts to configured ADK memory service if available.
            if job.memory_service is not None:
                if job.session is not None and hasattr(
                    job.memory_service, "add_session_to_memory"
                ):
                    await job.memory_service.add_session_to_memory(job.session)
                    persisted_count = max(persisted_count, len(facts))
                elif facts and hasattr(job.memory_service, "add_memory"):
                    try:
                        from google.adk.memory.memory_entry import (  # type: ignore[import-not-found]
                            MemoryEntry,
                        )
                        from google.genai import types as genai_types  # type: ignore[import-not-found]

                        entries = [
                            MemoryEntry(
                                author="async_memory_consolidator",
                                content=genai_types.Content(
                                    role="user",
                                    parts=[genai_types.Part(text=fact)],
                                ),
                                custom_metadata={
                                    **job.custom_metadata,
                                    "job_id": job.job_id,
                                },
                            )
                            for fact in facts
                        ]
                        await job.memory_service.add_memory(
                            app_name=job.app_name,
                            user_id=job.user_id,
                            memories=entries,
                        )
                        persisted_count = len(entries)
                    except ImportError:
                        persisted_count = await asyncio.to_thread(
                            self._consolidate_to_sqlite_sync, job
                        )
            else:
                # 2. Offload SQLite write to a worker thread so the asyncio loop stays responsive.
                persisted_count = await asyncio.to_thread(
                    self._consolidate_to_sqlite_sync, job
                )

            self.completed_jobs += 1
            log_structured_event(
                logger,
                "memory_consolidation_completed",
                "Completed non-blocking background memory consolidation.",
                job_id=job.job_id,
                user_id=job.user_id,
                persisted_facts=persisted_count,
            )

    async def _worker_loop(self) -> None:
        assert self._queue is not None
        while True:
            job = await self._queue.get()
            try:
                await self._process_job(job)
            except Exception as exc:  # pragma: no cover - defensive worker guard
                self.failed_jobs += 1
                log_structured_event(
                    logger,
                    "memory_consolidation_failed",
                    f"Background memory consolidation job failed: {exc}",
                    job_id=job.job_id,
                    user_id=job.user_id,
                )
            finally:
                self._queue.task_done()

    async def drain(self, timeout_seconds: float = 5.0) -> None:
        """Wait for all currently queued background consolidation jobs to finish."""
        if self._queue is not None:
            await asyncio.wait_for(self._queue.join(), timeout=timeout_seconds)

    async def close(self) -> None:
        """Gracefully drain pending jobs and stop the background worker task."""
        if self._queue is not None:
            try:
                await self.drain(timeout_seconds=3.0)
            except asyncio.TimeoutError:
                pass
        if self._worker_task is not None and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        self._worker_task = None


SequenceLike = list[str] | tuple[str, ...]

_DEFAULT_CONSOLIDATOR: AsyncMemoryConsolidator | None = None


def get_async_memory_consolidator() -> AsyncMemoryConsolidator:
    """Return the process-wide ``AsyncMemoryConsolidator`` singleton."""
    global _DEFAULT_CONSOLIDATOR
    if _DEFAULT_CONSOLIDATOR is None:
        _DEFAULT_CONSOLIDATOR = AsyncMemoryConsolidator()
    return _DEFAULT_CONSOLIDATOR
