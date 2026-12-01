"""Dispatch file ingestion and persist its source provenance."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased, sessionmaker

from domain.schemas import IngestionResult
from eg_common.logging import log_event
from eg_common.settings import Settings, get_settings
from persistence.models import AnalysisRunRow, DocumentRow, ProjectRow
from persistence.repositories import PersistenceNotFoundError, PersistenceRepository
from worker.ingestion.csv_parser import ingest_csv
from worker.ingestion.pdf_parser import ScannedPdfError, ingest_pdf
from worker.orchestration.claims import extract_and_persist_claims
from worker.orchestration.embeddings import EmbeddingService, generate_document_embeddings
from worker.orchestration.nli import NLIService
from worker.orchestration.reranking import EvidenceReranker
from worker.orchestration.semantic_verification import generate_document_verdicts
from worker.orchestration.verification import (
    prepare_analysis_run,
    verify_and_persist_document_claims,
)

_logger = logging.getLogger("evidencegraph.worker.ingestion")


def ingest_document(
    path: Path,
    document_id: UUID,
    file_hash: str,
    file_type: str,
) -> IngestionResult:
    """Dispatch a PDF or CSV to B's parser and return a safe processing error on failure."""
    try:
        if file_type == "pdf":
            chunks = ingest_pdf(path, document_id, file_hash)
        elif file_type == "csv":
            chunks = ingest_csv(path, document_id, file_hash)
        else:
            return IngestionResult(processing_error="unsupported_file_type")
    except ScannedPdfError:
        return IngestionResult(processing_error="scanned_pdf_unsupported")
    except Exception:
        return IngestionResult(processing_error="parse_failed")
    return IngestionResult(chunks=chunks)


def register_document(
    session: Session,
    *,
    project_id: UUID,
    document_id: UUID,
    filename: str,
    file_hash: str,
    storage_path: str,
    file_type: str,
    parent_document_id: UUID | None = None,
) -> DocumentRow:
    """Persist a project and uploaded file using the persistence repository."""
    repository = PersistenceRepository(session)
    repository.create_project(project_id)
    return repository.create_document(
        document_id=document_id,
        project_id=project_id,
        filename=filename,
        file_hash=file_hash,
        storage_path=storage_path,
        file_type=file_type,
        parent_document_id=parent_document_id,
    )


def persist_document_ingestion(session: Session, document_id: UUID) -> IngestionResult:
    """Ingest one stored document and persist chunks and source locations idempotently."""
    document = session.get(DocumentRow, document_id)
    if document is None:
        raise PersistenceNotFoundError(f"document {document_id} does not exist")
    result = ingest_document(
        Path(document.storage_path), document.id, document.file_hash, document.file_type
    )
    PersistenceRepository(session).store_ingestion_result(document.id, result)
    document.status = "error" if result.processing_error else "complete"
    session.flush()
    log_event(
        _logger,
        "document_ingestion_finished",
        project_id=str(document.project_id),
        document_id=str(document.id),
        count=len(result.chunks),
        error_code=result.processing_error,
    )
    return result


def process_next_document(
    session_factory: sessionmaker[Session],
    *,
    embedding_service: EmbeddingService | None = None,
    nli_service: NLIService | None = None,
    reranker: EvidenceReranker | None = None,
) -> bool:
    """Claim and process one queued document; return whether work was found."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    with session_factory() as session, session.begin():
        companion = aliased(DocumentRow)
        unfinished_companion = (
            select(companion.id)
            .where(
                companion.parent_document_id == DocumentRow.id,
                (
                    companion.status.in_(("queued", "processing"))
                    | companion.available_at.is_not(None)
                ),
            )
            .exists()
        )
        document = session.scalar(
            select(DocumentRow)
            .where(
                (DocumentRow.status == "queued") | (DocumentRow.available_at <= now),
                ~unfinished_companion,
                select(ProjectRow.id)
                .where(ProjectRow.id == DocumentRow.project_id, ProjectRow.deleted_at.is_(None))
                .exists(),
            )
            .order_by(DocumentRow.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if document is None:
            return False
        run = (
            prepare_analysis_run(session, document, settings)
            if document.file_type == "pdf"
            else None
        )
        run_id = run.id if run is not None else None
        if document.attempts >= settings.job_max_attempts:
            document.status = "error"
            document.processing_error = "attempts_exhausted"
            document.available_at = None
            if run is not None:
                run.status = "error"
                run.error_code = "attempts_exhausted"
                run.completed_at = now
            return True
        document.attempts += 1
        attempt = document.attempts
        document.available_at = now + timedelta(seconds=settings.job_lock_timeout_seconds)
        document.processing_error = None
        document_id = document.id
        document.status = "processing"
        if run is not None:
            run.status = "processing"
            run.error_code = None
            run.completed_at = None
        session.flush()

    processing_error = "persistence_failed"
    try:
        with session_factory() as session, session.begin():
            owner = session.get(DocumentRow, document_id, with_for_update=True)
            if owner is None or owner.attempts != attempt or owner.status != "processing":
                return True
            project = session.get(ProjectRow, owner.project_id)
            if project is None or project.deleted_at is not None:
                return True
            owner.available_at = None
            persisted_run = session.get(AnalysisRunRow, run_id) if run_id is not None else None
            run_settings = settings
            if persisted_run is not None:
                effective = {
                    name: value
                    for name, value in persisted_run.configuration.items()
                    if name in Settings.model_fields
                }
                run_settings = settings.model_copy(update=effective)
            result = persist_document_ingestion(session, document_id)
            if result.processing_error is None:
                processing_error = "embedding_generation_failed"
                generate_document_embeddings(
                    session,
                    document_id,
                    embedding_service=embedding_service,
                )
                processing_error = "claim_extraction_failed"
                extract_and_persist_claims(session, document_id)
                processing_error = "numeric_verification_failed"
                numeric_outputs = verify_and_persist_document_claims(
                    session,
                    document_id,
                    settings=run_settings,
                    embedding_service=embedding_service,
                )
                processing_error = "semantic_verification_failed"
                generate_document_verdicts(
                    session,
                    document_id,
                    numeric_outputs=numeric_outputs,
                    settings=run_settings,
                    embedding_service=embedding_service,
                    nli_service=nli_service,
                    reranker=reranker,
                )
            if persisted_run is not None:
                persisted_run.status = "error" if result.processing_error else "complete"
                persisted_run.error_code = result.processing_error
                persisted_run.completed_at = datetime.now(timezone.utc)
    except Exception:
        with session_factory() as session, session.begin():
            document = session.get(DocumentRow, document_id, with_for_update=True)
            if (
                document is not None
                and document.status == "processing"
                and document.attempts == attempt
            ):
                delay = settings.job_backoff_base_seconds * 2 ** (attempt - 1)
                document.available_at = (
                    datetime.now(timezone.utc) + timedelta(seconds=delay)
                    if attempt < settings.job_max_attempts
                    else None
                )
                document.status = "error"
                document.processing_error = processing_error
                failed_run = session.get(AnalysisRunRow, run_id) if run_id is not None else None
                if failed_run is not None:
                    failed_run.status = "error"
                    failed_run.error_code = processing_error
                    failed_run.completed_at = datetime.now(timezone.utc)
                session.flush()
        raise
    return True
