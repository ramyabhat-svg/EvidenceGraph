"""Minimal worker process lifecycle for the platform skeleton."""

import logging
import signal
import threading
from uuid import UUID

from domain.schemas import AnchorKind, Claim, ClaimType, EvidenceChunk, SourceAnchor
from eg_common.logging import configure_logging, log_event
from eg_common.settings import get_settings
from persistence.session import get_session_factory
from worker.orchestration.embeddings import get_embedding_service
from worker.orchestration.ingestion import process_next_document
from worker.orchestration.nli import get_nli_service
from worker.orchestration.reranking import get_reranker_service
from worker.orchestration.run_identity import experiment_config


def check_models(use_nli: bool, use_reranker: bool) -> None:
    """Exercise each enabled model before taking a production job."""
    sample = "The study reported 90% accuracy."
    probe_id = UUID(int=0)
    anchor = SourceAnchor(
        anchor_id="readiness",
        document_id=probe_id,
        kind=AnchorKind.PARAGRAPH,
        extraction_method="readiness",
        parser_version="readiness",
    )
    claim = Claim(
        claim_id=probe_id,
        document_id=probe_id,
        claim_text=sample,
        claim_type=ClaimType.QUANTITATIVE,
        source_anchor_id=anchor.anchor_id,
        char_start=0,
        char_end=len(sample),
        extraction_method="readiness",
        extraction_confidence=1.0,
    )
    chunk = EvidenceChunk(chunk_id=probe_id, document_id=probe_id, anchor=anchor, text=sample)
    get_embedding_service().embed_texts([sample])
    if use_nli:
        get_nli_service().classify_pairs([(sample, sample)])
    if use_reranker:
        get_reranker_service().score_pairs(claim, [chunk])


def main() -> None:
    """Log startup, idle until shutdown, and exit cleanly on termination signals."""
    settings = get_settings()
    configure_logging(settings.log_level)
    logger = logging.getLogger("evidencegraph.worker")
    stop_event = threading.Event()

    def request_shutdown(_signal_number: int, _frame: object) -> None:
        stop_event.set()

    signal.signal(signal.SIGTERM, request_shutdown)
    signal.signal(signal.SIGINT, request_shutdown)
    log_event(logger, "worker_started")
    experiment = experiment_config(settings) or {}
    ready = False
    while not stop_event.wait(timeout=settings.worker_poll_seconds):
        if not ready:
            try:
                check_models(
                    experiment.get("verification", {}).get("use_nli", True),
                    experiment.get("retrieval", {}).get("use_reranker", True),
                )
            except Exception:
                log_event(logger, "worker_models_unready", level=logging.ERROR)
                continue
            ready = True
            log_event(logger, "worker_models_ready")
        try:
            process_next_document(get_session_factory())
        except Exception:
            log_event(
                logger,
                "document_processing_failed",
                error_code="worker_processing_failed",
                level=logging.ERROR,
            )
    log_event(logger, "worker_stopped")


if __name__ == "__main__":
    main()
