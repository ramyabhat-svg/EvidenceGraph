"""Project and review views of the native engineering pipeline."""

from __future__ import annotations

import html
import json
import re
import tempfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Literal, TypeVar
from uuid import UUID, uuid4
from zipfile import ZipFile

import pdfplumber
from fastapi import APIRouter, File, Form, Query, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, HTMLResponse, Response
from PIL import Image, ImageDraw
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from starlette.background import BackgroundTask

from apps.api.documents import _file_type, _remove_stored_file, _store_upload
from domain.entities import VerdictStatus
from eg_common.errors import AppError, ConflictError, NotFoundError
from eg_common.settings import Settings
from persistence.models import (
    AnalysisRunRow,
    Base,
    ClaimRow,
    DocumentRow,
    EvidenceChunkRow,
    NLIResultRow,
    NumericCheckRow,
    ProjectRow,
    RerankerResultRow,
    SourceLocationRow,
    VerdictEvidenceRow,
    VerdictRow,
    VerificationResultRow,
    WorkspaceReviewRow,
)
from persistence.repositories import PersistenceRepository
from worker.orchestration.verification import prepare_analysis_run

Payload = dict[str, Any]
Row = TypeVar("Row", bound=Base)


class ProjectInput(BaseModel):
    """User-supplied project metadata."""

    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None


class DocumentSelection(BaseModel):
    """PDFs selected for a bulk download."""

    document_ids: list[UUID] = Field(min_length=1, max_length=100)


class RenameInput(BaseModel):
    """New display name for a project."""

    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=255)


class VerificationSettingsInput(BaseModel):
    """Validated per-project thresholds."""

    model_config = ConfigDict(extra="forbid")
    policy_tau_ext: float = Field(ge=0, le=1)
    policy_tau_ret: float = Field(ge=0, le=1)
    policy_tau_e: float = Field(ge=0, le=1)
    policy_tau_c: float = Field(ge=0, le=1)


class AnalysisInput(BaseModel):
    """Optional checked-in experiment for a manual rerun."""

    experiment_name: str | None = None
    verification_settings: VerificationSettingsInput | None = None


class ReviewInput(BaseModel):
    """A human decision and its rationale."""

    model_config = ConfigDict(str_strip_whitespace=True)
    reviewer_id: str = Field(min_length=1, max_length=255)
    override_verdict: VerdictStatus
    note: str = Field(min_length=1)
    flag_for_rerun: bool = False
    run_id: UUID | None = None


def _utc(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _get(db: Session, table: type[Row], key: UUID) -> Row:
    row = db.get(table, key)
    if row is None:
        raise NotFoundError()
    if isinstance(row, ProjectRow) and row.deleted_at is not None:
        raise NotFoundError()
    if isinstance(row, DocumentRow):
        _get(db, ProjectRow, row.project_id)
    if isinstance(row, (ClaimRow, AnalysisRunRow)):
        _get(db, DocumentRow, row.document_id)
    return row


def _project(db: Session, row: ProjectRow) -> Payload:
    count = db.scalar(
        select(func.count(DocumentRow.id)).where(
            DocumentRow.project_id == row.id, DocumentRow.file_type == "pdf"
        )
    )
    return dict(
        project_id=row.id,
        name=row.name or str(row.id),
        description=row.description,
        created_at=_utc(row.created_at),
        document_count=count,
    )


def _document(db: Session, row: DocumentRow) -> Payload:
    files = PersistenceRepository(db).get_document_files(row.id)
    statuses = {
        "queued" if file.status == "error" and file.available_at is not None else file.status
        for file in files
        if file is row or file.status != "error" or file.available_at is not None
    }
    status = next(s for s in ("error", "processing", "queued", "complete") if s in statuses)
    count = db.scalar(select(func.count(ClaimRow.id)).where(ClaimRow.document_id == row.id))
    return dict(
        document_id=row.id,
        project_id=row.project_id,
        status=status,
        display_name=row.display_name or row.filename,
        filename=row.filename,
        created_at=_utc(row.uploaded_at),
        claim_count=count if status == "complete" else None,
        progress_message=status,
        error_message=next((f.processing_error for f in files if f.processing_error), None),
    )


def _anchor(anchor: SourceLocationRow) -> Payload:
    return dict(
        element_type=anchor.kind,
        anchor_id=anchor.anchor_id,
        page=anchor.page,
        row=anchor.row,
        col=anchor.col,
        char_start=anchor.char_start,
        char_end=anchor.char_end,
        table_id=str(anchor.table_index) if anchor.table_index is not None else None,
    )


def _summary(db: Session, claim: ClaimRow, verdict: VerdictRow) -> Payload:
    return dict(
        claim_id=claim.id,
        claim_text=claim.claim_text,
        claim_type=claim.claim_type,
        extraction_method=claim.extraction_method,
        extraction_confidence=claim.extraction_confidence,
        source_anchor=_anchor(_get(db, SourceLocationRow, claim.source_location_id)),
        verdict_status=verdict.status,
        confidence=verdict.confidence,
    )


def _latest(db: Session, claim_id: UUID) -> VerdictRow:
    verdict = db.scalar(
        select(VerdictRow)
        .join(AnalysisRunRow)
        .where(VerdictRow.claim_id == claim_id)
        .order_by(AnalysisRunRow.created_at.desc(), AnalysisRunRow.id.desc())
        .limit(1)
    )
    if verdict is None:
        raise NotFoundError("The claim has no completed verdict.")
    return verdict


def _review(review: WorkspaceReviewRow, verdict: VerdictRow) -> Payload:
    return dict(
        review_id=review.id,
        claim_id=verdict.claim_id,
        run_id=verdict.run_id,
        reviewer_id=review.reviewer_id,
        override_verdict=review.override_verdict,
        previous_verdict=verdict.status,
        note=review.note,
        flag_for_rerun=review.flag_for_rerun,
        created_at=_utc(review.created_at),
    )


def _history(db: Session, claim_id: UUID, run_id: UUID | None = None) -> list[Payload]:
    query = (
        select(WorkspaceReviewRow, VerdictRow)
        .join(VerdictRow)
        .where(VerdictRow.claim_id == claim_id)
    )
    if run_id is not None:
        query = query.where(VerdictRow.run_id == run_id)
    return [
        _review(r, v)
        for r, v in db.execute(
            query.order_by(WorkspaceReviewRow.created_at.desc(), WorkspaceReviewRow.id.desc())
        )
    ]


def _trace(db: Session, claim: ClaimRow, verdict: VerdictRow, run: AnalysisRunRow) -> Payload:
    nli = db.scalars(
        select(NLIResultRow).where(NLIResultRow.claim_id == claim.id, NLIResultRow.run_id == run.id)
    ).all()
    scores: dict[UUID, float] = {
        evidence_id: score
        for evidence_id, score in db.execute(
            select(RerankerResultRow.evidence_chunk_id, RerankerResultRow.score).where(
                RerankerResultRow.claim_id == claim.id, RerankerResultRow.run_id == run.id
            )
        )
    }
    checks = db.execute(
        select(NumericCheckRow, VerificationResultRow.reason)
        .join(VerificationResultRow)
        .where(VerificationResultRow.claim_id == claim.id, VerificationResultRow.run_id == run.id)
        .order_by(VerificationResultRow.slot_index, NumericCheckRow.check_index)
    ).all()
    ids = set(
        db.scalars(
            select(VerdictEvidenceRow.evidence_chunk_id).where(
                VerdictEvidenceRow.verdict_id == verdict.id
            )
        )
    ).union(scores, (n.evidence_chunk_id for n in nli), (c.evidence_chunk_id for c, _ in checks))
    policy_inputs = verdict.policy_inputs or {}
    retrieval = {
        str(item["evidence_id"]): item
        for item in policy_inputs.get("retrieval", [])
        if isinstance(item, dict) and "evidence_id" in item
    }
    evidence = []
    for chunk, location in db.execute(
        select(EvidenceChunkRow, SourceLocationRow)
        .join(SourceLocationRow, SourceLocationRow.id == EvidenceChunkRow.source_location_id)
        .where(EvidenceChunkRow.id.in_(ids))
        .order_by(EvidenceChunkRow.id)
    ):
        evidence.append(
            dict(
                evidence_id=chunk.id,
                document_id=chunk.document_id,
                evidence_text=chunk.text,
                source_anchor=_anchor(location),
                retrieval_rank=(retrieval.get(str(chunk.id), {}).get("retrieval_rank")),
                relevance_rank=retrieval.get(str(chunk.id), {}).get("rank"),
                retrieval_score=retrieval.get(str(chunk.id), {}).get("retrieval_score"),
                bm25_score=retrieval.get(str(chunk.id), {}).get("bm25_score"),
                dense_score=retrieval.get(str(chunk.id), {}).get("dense_score"),
                bm25_rank=retrieval.get(str(chunk.id), {}).get("bm25_rank"),
                dense_rank=retrieval.get(str(chunk.id), {}).get("dense_rank"),
                rrf_score=retrieval.get(str(chunk.id), {}).get("rrf_score"),
                reranker_score=scores.get(chunk.id),
            )
        )
    evidence.sort(
        key=lambda item: (
            item["relevance_rank"] is None,
            item["relevance_rank"] if item["relevance_rank"] is not None else 0,
            str(item["evidence_id"]),
        )
    )
    return dict(
        _summary(db, claim, verdict),
        document_id=claim.document_id,
        numeric_slots=claim.numeric_slots,
        retrieved_evidence=evidence,
        nli_results=[
            dict(
                evidence_id=n.evidence_chunk_id,
                label=n.label,
                model_name=n.model_id,
                model_revision=n.model_revision,
                probabilities=dict(
                    contradiction=n.contradiction_score,
                    entailment=n.entailment_score,
                    neutral=n.neutral_score,
                ),
            )
            for n in nli
        ],
        scientific_checks=[
            item.model_dump(mode="json")
            for item in PersistenceRepository(db).list_pack_validation_results(run.id, claim.id)
        ],
        numeric_checks=[
            dict(
                evidence_id=c.evidence_chunk_id,
                result=c.result,
                trace=c.trace,
                tolerance=format(c.tolerance, "f") if c.tolerance is not None else None,
                incomparable_reason=(
                    "Different fields: " + ", ".join(c.failed_slots)
                    if c.result == "incomparable" and c.failed_slots
                    else None
                ),
            )
            for c, _reason in checks
        ],
        verdict=dict(
            verdict_status=verdict.status,
            policy_rule_fired=verdict.reason,
            policy_version=verdict.policy_version,
            abstention_reason=verdict.reason if verdict.status == "Needs Review" else None,
            reason=verdict.reason,
            explanation=verdict.explanation,
            confidence=verdict.confidence,
            policy_inputs=policy_inputs,
            run_id=run.id,
            run_timestamp=_utc(run.completed_at or run.created_at),
        ),
    )


def _run(db: Session, run: AnalysisRunRow) -> Payload:
    doc = _get(db, DocumentRow, run.document_id)
    companion = db.scalar(
        select(DocumentRow.file_hash).where(DocumentRow.parent_document_id == doc.id)
    )
    snapshot = run.configuration.get("evidence_snapshot")
    if snapshot is not None:
        children = db.scalars(
            select(DocumentRow.id).where(DocumentRow.parent_document_id == doc.id)
        )
        companion = next(
            (snapshot[str(child)] for child in children if str(child) in snapshot), None
        )
    count = db.scalar(select(func.count(VerdictRow.id)).where(VerdictRow.run_id == run.id))
    return dict(
        run_id=run.id,
        document_id=doc.id,
        started_at=_utc(run.created_at),
        completed_at=_utc(run.completed_at),
        status=run.status,
        claim_count=count,
        error_count=int(run.error_code is not None),
        error_code=run.error_code,
        policy_version=run.policy_version,
        configuration=run.configuration,
        model_versions=run.model_versions,
        pipeline_versions=dict(run.model_versions, policy=run.policy_version),
        experiment_config=run.configuration.get("experiment_config"),
        input_hashes=dict(pdf_sha256=doc.file_hash, csv_sha256=companion),
        evidence_snapshot=snapshot,
    )


def latest_workspace_verdicts(project_id: UUID) -> Any:
    latest_run = (
        select(AnalysisRunRow.id)
        .where(AnalysisRunRow.document_id == DocumentRow.id, AnalysisRunRow.status == "complete")
        .order_by(AnalysisRunRow.created_at.desc(), AnalysisRunRow.id.desc())
        .limit(1)
        .correlate(DocumentRow)
        .scalar_subquery()
    )
    return (
        select(VerdictRow.id, VerdictRow.status)
        .join(ClaimRow, ClaimRow.id == VerdictRow.claim_id)
        .join(DocumentRow, DocumentRow.id == ClaimRow.document_id)
        .where(DocumentRow.project_id == project_id, VerdictRow.run_id == latest_run)
    )


def claim_evidence_locations(db: Session, verdict_id: UUID) -> list[Payload]:
    rows = db.execute(
        select(EvidenceChunkRow, SourceLocationRow, DocumentRow)
        .join(VerdictEvidenceRow, VerdictEvidenceRow.evidence_chunk_id == EvidenceChunkRow.id)
        .join(SourceLocationRow, SourceLocationRow.id == EvidenceChunkRow.source_location_id)
        .join(DocumentRow, DocumentRow.id == EvidenceChunkRow.document_id)
        .where(VerdictEvidenceRow.verdict_id == verdict_id)
        .order_by(DocumentRow.filename, SourceLocationRow.page, EvidenceChunkRow.id)
    )
    return [
        dict(
            evidence_id=chunk.id,
            evidence_text=chunk.text,
            source_anchor=_anchor(anchor),
            document_id=doc.id,
            document_name=doc.display_name or doc.filename,
        )
        for chunk, anchor, doc in rows
    ]


def _pdf_path(document: DocumentRow, settings: Settings) -> Path:
    path = Path(document.storage_path).resolve()
    if (
        document.file_type != "pdf"
        or not path.is_relative_to(settings.storage_root.resolve())
        or not path.is_file()
    ):
        raise NotFoundError("The original PDF is unavailable.")
    return path


def render_pdf_page(
    path: Path,
    page: int,
    source: SourceLocationRow | None,
    passage: str | None,
) -> Response:
    with pdfplumber.open(path) as pdf:
        if not 1 <= page <= len(pdf.pages):
            raise NotFoundError("The requested PDF page does not exist.")
        current = pdf.pages[page - 1]
        image = current.to_image(width=1100, height=None)
        boxes: list[tuple[float, float, float, float]] = []
        if source is not None and source.table_index is not None and source.row is not None:
            tables = current.find_tables()
            if source.table_index < len(tables):
                table = tables[source.table_index]
                if source.row < len(table.rows):
                    boxes.append(table.rows[source.row].bbox)
        elif passage and passage.strip():
            pattern = r"\s+".join(re.escape(word) for word in passage.split())
            for hit in current.search(pattern, case=False):
                lines: dict[float, list[Any]] = {}
                for char in hit["chars"]:
                    lines.setdefault(round(char["top"], 1), []).append(char)
                for chars in lines.values():
                    boxes.append(
                        (
                            min(c["x0"] for c in chars),
                            min(c["top"] for c in chars),
                            max(c["x1"] for c in chars),
                            max(c["bottom"] for c in chars),
                        )
                    )
        if not boxes and source is not None and source.bbox:
            if len(source.bbox) == 4:
                x0, top, x1, bottom = source.bbox
                boxes.append((x0, top, x1, bottom))
        base = image.original.convert("RGBA")
        overlay = Image.new("RGBA", base.size)
        draw = ImageDraw.Draw(overlay)
        x_origin, y_origin, _, _ = current.bbox
        for x0, y0, x1, y1 in boxes:
            draw.rectangle(
                (
                    (x0 - x_origin) * image.scale,
                    (y0 - y_origin) * image.scale,
                    (x1 - x_origin) * image.scale,
                    (y1 - y_origin) * image.scale,
                ),
                fill=(255, 208, 65, 112),
                outline=(161, 108, 10, 210),
                width=2,
            )
        data = BytesIO()
        Image.alpha_composite(base, overlay).convert("RGB").save(data, format="PNG")
        return Response(
            data.getvalue(),
            media_type="image/png",
            headers={
                "X-Evidence-Highlight": "found" if boxes else "unavailable",
                "X-PDF-Page-Count": str(len(pdf.pages)),
            },
        )


def create_workspace_router(settings: Settings, sessions: sessionmaker[Session]) -> APIRouter:
    """Adapt persisted engineering records for the review workspace."""
    router = APIRouter(prefix="/workspace")

    @router.post("/projects", status_code=201)
    def create_project(body: ProjectInput) -> Payload:
        """Create a named engineering project."""
        with sessions.begin() as db:
            project = ProjectRow(**body.model_dump(), created_at=datetime.now(timezone.utc))
            db.add(project)
            db.flush()
            return _project(db, project)

    @router.get("/projects")
    def projects() -> Payload:
        """List projects in creation order."""
        with sessions() as db:
            rows = [
                _project(db, p)
                for p in db.scalars(
                    select(ProjectRow)
                    .where(ProjectRow.deleted_at.is_(None))
                    .order_by(ProjectRow.created_at.desc().nulls_last(), ProjectRow.id)
                )
            ]
            return dict(projects=rows, total=len(rows))

    @router.get("/projects/{project_id}")
    def project(project_id: UUID) -> Payload:
        """Read a single project."""
        with sessions() as db:
            return _project(db, _get(db, ProjectRow, project_id))

    @router.patch("/projects/{project_id}")
    def rename_project(project_id: UUID, body: RenameInput) -> Payload:
        with sessions.begin() as db:
            row = _get(db, ProjectRow, project_id)
            row.name = body.name
            return _project(db, row)

    @router.post("/projects/{project_id}/duplicate", status_code=201)
    def duplicate_project(project_id: UUID, body: RenameInput) -> Payload:
        with sessions.begin() as db:
            source = _get(db, ProjectRow, project_id)
            row = ProjectRow(
                name=body.name,
                description=source.description,
                created_at=datetime.now(timezone.utc),
            )
            db.add(row)
            db.flush()
            return _project(db, row)

    @router.get("/projects/{project_id}/overview")
    def overview(project_id: UUID) -> Payload:
        with sessions() as db:
            project = _get(db, ProjectRow, project_id)
            latest = latest_workspace_verdicts(project_id).subquery()
            counts = dict(
                db.execute(select(latest.c.status, func.count()).group_by(latest.c.status))
                .tuples()
                .all()
            )
            runs = db.scalar(
                select(func.count(AnalysisRunRow.id))
                .join(DocumentRow)
                .where(
                    DocumentRow.project_id == project_id,
                    DocumentRow.file_type == "pdf",
                )
            )
            return dict(
                project=_project(db, project),
                claims=sum(counts.values()),
                supported=counts.get("Supported", 0),
                needs_review=counts.get("Needs Review", 0),
                contradicted=counts.get("Contradicted", 0),
                runs=runs or 0,
            )

    @router.get("/projects/{project_id}/claims")
    def project_claims(
        project_id: UUID,
        q: str = Query("", max_length=255),
        status: VerdictStatus | None = None,
        page: int = Query(1, ge=1),
    ) -> Payload:
        with sessions() as db:
            _get(db, ProjectRow, project_id)
            latest = latest_workspace_verdicts(project_id).subquery()
            query = (
                select(ClaimRow, VerdictRow, DocumentRow)
                .select_from(ClaimRow)
                .join(VerdictRow, VerdictRow.claim_id == ClaimRow.id)
                .join(latest, latest.c.id == VerdictRow.id)
                .join(DocumentRow, DocumentRow.id == ClaimRow.document_id)
            )
            if q.strip():
                query = query.where(ClaimRow.claim_text.icontains(q.strip(), autoescape=True))
            if status is not None:
                query = query.where(VerdictRow.status == status.value)
            total = db.scalar(select(func.count()).select_from(query.subquery()))
            rows = db.execute(
                query.order_by(DocumentRow.filename, ClaimRow.char_start, ClaimRow.id)
                .offset((page - 1) * 20)
                .limit(20)
            )
            return dict(
                total=total,
                claims=[
                    dict(
                        _summary(db, claim, verdict),
                        document_id=doc.id,
                        document_name=doc.display_name or doc.filename,
                        evidence_locations=claim_evidence_locations(db, verdict.id),
                    )
                    for claim, verdict, doc in rows
                ],
            )

    @router.get("/projects/{project_id}/evidence")
    def project_evidence(
        project_id: UUID,
        q: str = Query("", max_length=255),
        page: int = Query(1, ge=1),
    ) -> Payload:
        with sessions() as db:
            _get(db, ProjectRow, project_id)
            query = (
                select(EvidenceChunkRow, SourceLocationRow, DocumentRow)
                .join(
                    SourceLocationRow, SourceLocationRow.id == EvidenceChunkRow.source_location_id
                )
                .join(DocumentRow, DocumentRow.id == EvidenceChunkRow.document_id)
                .where(DocumentRow.project_id == project_id, DocumentRow.status == "complete")
            )
            if q.strip():
                query = query.where(EvidenceChunkRow.text.icontains(q.strip(), autoescape=True))
            total = db.scalar(select(func.count()).select_from(query.subquery()))
            rows = db.execute(
                query.order_by(DocumentRow.filename, SourceLocationRow.page, EvidenceChunkRow.id)
                .offset((page - 1) * 20)
                .limit(20)
            )
            return dict(
                total=total,
                evidence=[
                    dict(
                        evidence_id=chunk.id,
                        evidence_text=chunk.text,
                        source_anchor=_anchor(anchor),
                        document_id=doc.id,
                        document_name=doc.display_name or doc.filename,
                    )
                    for chunk, anchor, doc in rows
                ],
            )

    @router.post("/projects/{project_id}/downloads")
    def download_selection(project_id: UUID, body: DocumentSelection) -> FileResponse:
        with sessions() as db:
            _get(db, ProjectRow, project_id)
            files = []
            for document_id in dict.fromkeys(body.document_ids):
                doc = _get(db, DocumentRow, document_id)
                if doc.project_id != project_id:
                    raise NotFoundError()
                files.append((doc.id, doc.filename, _pdf_path(doc, settings)))
        archive = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
        archive.close()
        path = Path(archive.name)
        try:
            with ZipFile(path, "w") as output:
                for document_id, name, source in files:
                    output.write(source, f"{document_id}/{Path(name).name}")
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return FileResponse(
            path,
            filename="project-papers.zip",
            media_type="application/zip",
            background=BackgroundTask(path.unlink, missing_ok=True),
        )

    @router.get("/documents/{document_id}/pdf")
    def original_pdf(document_id: UUID, download: bool = False) -> FileResponse:
        with sessions() as db:
            doc = _get(db, DocumentRow, document_id)
            return FileResponse(
                _pdf_path(doc, settings),
                filename=doc.filename,
                media_type="application/pdf",
                content_disposition_type="attachment" if download else "inline",
            )

    @router.get("/documents/{document_id}/pdf/pages/{page}")
    def pdf_page(
        document_id: UUID,
        page: int,
        anchor: str | None = Query(None, max_length=512),
        passage: str | None = Query(None, max_length=1600),
    ) -> Response:
        with sessions() as db:
            doc = _get(db, DocumentRow, document_id)
            source = (
                db.scalar(
                    select(SourceLocationRow).where(
                        SourceLocationRow.document_id == doc.id,
                        SourceLocationRow.anchor_id == anchor,
                        SourceLocationRow.page == page,
                    )
                )
                if anchor
                else None
            )
            return render_pdf_page(_pdf_path(doc, settings), page, source, passage)

    @router.delete("/projects/{project_id}")
    def delete_project(project_id: UUID) -> Payload:
        """Remove a project from the workspace and stop scheduling its documents."""
        with sessions.begin() as db:
            project = db.get(ProjectRow, project_id, with_for_update=True)
            if project is None:
                raise NotFoundError()
            if project.deleted_at is None:
                project.deleted_at = datetime.now(timezone.utc)
        return {"project_id": project_id}

    @router.get("/projects/{project_id}/documents")
    def documents(project_id: UUID) -> Payload:
        """List papers and combined PDF/CSV worker status."""
        with sessions() as db:
            _get(db, ProjectRow, project_id)
            docs = [
                _document(db, d)
                for d in db.scalars(
                    select(DocumentRow)
                    .where(DocumentRow.project_id == project_id, DocumentRow.file_type == "pdf")
                    .order_by(DocumentRow.uploaded_at.desc().nulls_last(), DocumentRow.id)
                )
            ]
            return dict(project_id=project_id, documents=docs, total=len(docs))

    @router.post("/projects/{project_id}/documents", status_code=202)
    def upload(
        project_id: UUID,
        pdf_file: UploadFile = File(...),
        csv_file: UploadFile | None = File(None),
        document_name: str | None = Form(None, max_length=512),
    ) -> Payload:
        """Validate and queue the PDF and optional companion in one transaction."""
        paths: list[Path] = []
        pdf_id = uuid4()
        try:
            with sessions.begin() as db:
                _get(db, ProjectRow, project_id)
                repo = PersistenceRepository(db)
                for file, kind, uid, parent in [
                    (pdf_file, "pdf", pdf_id, None),
                    (csv_file, "csv", uuid4(), pdf_id),
                ]:
                    if file is None:
                        continue
                    filename = file.filename or ""
                    if len(filename) > 512 or _file_type(filename) != kind:
                        raise AppError(
                            "invalid_file_type",
                            "Choose a valid file for this field.",
                            kind + "_file",
                        )
                    path, digest = _store_upload(
                        file,
                        settings=settings,
                        project_id=project_id,
                        document_id=uid,
                        file_type=_file_type(filename),
                    )
                    paths.append(path)
                    repo.create_document(
                        document_id=uid,
                        project_id=project_id,
                        filename=Path(filename).name,
                        file_hash=digest,
                        storage_path=str(path),
                        file_type=kind,
                        parent_document_id=parent,
                    )
                doc = _get(db, DocumentRow, pdf_id)
                doc.display_name = (document_name or "").strip() or doc.filename
                doc.uploaded_at = datetime.now(timezone.utc)
                result = _document(db, doc)
            return result
        except Exception as exc:
            for path in paths:
                _remove_stored_file(path, project_id)
            if isinstance(exc, IntegrityError):
                raise ConflictError(
                    "document_conflict", "An upload conflicts with an existing document."
                ) from exc
            raise

    @router.get("/documents/{document_id}")
    def document(document_id: UUID) -> Payload:
        """Read a paper and its processing state."""
        with sessions() as db:
            return _document(db, _get(db, DocumentRow, document_id))

    @router.get("/projects/{project_id}/verification-settings")
    def verification_settings(project_id: UUID) -> Payload:
        with sessions() as db:
            project = _get(db, ProjectRow, project_id)
            return {"thresholds": project.verification_settings}

    @router.put("/projects/{project_id}/verification-settings")
    def save_verification_settings(project_id: UUID, body: VerificationSettingsInput) -> Payload:
        with sessions.begin() as db:
            project = _get(db, ProjectRow, project_id)
            project.verification_settings = body.model_dump()
            return {"thresholds": project.verification_settings}

    @router.post("/documents/{document_id}/analyze", status_code=202)
    def rerun(document_id: UUID, body: AnalysisInput | None = None) -> Payload:
        with sessions.begin() as db:
            doc = db.get(DocumentRow, document_id, with_for_update=True)
            if doc is None or doc.file_type != "pdf":
                raise NotFoundError()
            if doc.status not in {"complete", "error"} or doc.available_at is not None:
                raise ConflictError("analysis_pending", "This paper already has pending work.")
            project = _get(db, ProjectRow, doc.project_id)
            if body is not None and body.verification_settings is not None:
                project.verification_settings = body.verification_settings.model_dump()
            doc.requested_run_id = uuid4()
            doc.status = "queued"
            doc.attempts = 0
            doc.processing_error = None
            config = settings
            if body is not None and body.experiment_name is not None:
                config = settings.model_copy(update={"experiment_name": body.experiment_name})
            try:
                run = prepare_analysis_run(db, doc, config)
            except ValueError as exc:
                raise AppError("unknown_experiment", str(exc), "experiment_name") from exc
            run.status = "queued"
            return dict(run_id=run.id, status=run.status)

    @router.get("/documents/{document_id}/claims")
    def claims(
        document_id: UUID,
        status: VerdictStatus | None = None,
        page: int = Query(1, ge=1),
        page_size: int = Query(20, ge=1, le=100),
    ) -> Payload:
        """Page through claims from the latest run with optional verdict filtering."""
        with sessions() as db:
            _get(db, DocumentRow, document_id)
            last = (
                select(AnalysisRunRow.id)
                .where(
                    AnalysisRunRow.document_id == document_id, AnalysisRunRow.status == "complete"
                )
                .order_by(AnalysisRunRow.created_at.desc(), AnalysisRunRow.id.desc())
                .limit(1)
                .scalar_subquery()
            )
            query = select(ClaimRow, VerdictRow).join(VerdictRow).where(VerdictRow.run_id == last)
            if status:
                query = query.where(VerdictRow.status == status.value)
            total = db.scalar(select(func.count()).select_from(query.subquery()))
            rows = db.execute(
                query.order_by(ClaimRow.char_start, ClaimRow.id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            return dict(
                document_id=document_id,
                total=total,
                page=page,
                page_size=page_size,
                claims=[_summary(db, c, v) for c, v in rows],
            )

    @router.get("/claims/{claim_id}")
    def claim_detail(claim_id: UUID) -> Payload:
        """Return the native trace and human review history."""
        with sessions() as db:
            claim = _get(db, ClaimRow, claim_id)
            verdict = _latest(db, claim_id)
            return dict(
                _trace(db, claim, verdict, _get(db, AnalysisRunRow, verdict.run_id)),
                review_history=_history(db, claim_id),
            )

    @router.get("/claims/{claim_id}/reviews")
    def reviews(claim_id: UUID) -> Payload:
        """Read chronological review history for a claim."""
        with sessions() as db:
            _get(db, ClaimRow, claim_id)
            rows = _history(db, claim_id)
            return dict(claim_id=claim_id, reviews=rows, total=len(rows))

    @router.post("/claims/{claim_id}/reviews", status_code=201)
    def review(claim_id: UUID, body: ReviewInput) -> Payload:
        """Record a human decision against the current system verdict."""
        with sessions.begin() as db:
            verdict: VerdictRow | None
            _get(db, ClaimRow, claim_id)
            if body.run_id is None:
                verdict = _latest(db, claim_id)
            else:
                verdict = db.scalar(
                    select(VerdictRow).where(
                        VerdictRow.claim_id == claim_id,
                        VerdictRow.run_id == body.run_id,
                    )
                )
                if verdict is None:
                    raise NotFoundError()
            event = WorkspaceReviewRow(
                verdict_id=verdict.id, **body.model_dump(mode="json", exclude={"run_id"})
            )
            db.add(event)
            db.flush()
            return _review(event, verdict)

    @router.get("/projects/{project_id}/runs")
    def runs(
        project_id: UUID, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)
    ) -> Payload:
        """List stored analysis runs for project papers."""
        with sessions() as db:
            _get(db, ProjectRow, project_id)
            query = (
                select(AnalysisRunRow)
                .join(DocumentRow)
                .where(DocumentRow.project_id == project_id, DocumentRow.file_type == "pdf")
            )
            total = db.scalar(select(func.count()).select_from(query.subquery()))
            results = db.scalars(
                query.order_by(AnalysisRunRow.created_at.desc(), AnalysisRunRow.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            return dict(
                runs=[_run(db, r) for r in results], page=page, page_size=page_size, total=total
            )

    @router.get("/runs/{run_id}")
    def run_detail(run_id: UUID) -> Payload:
        """Read the engineering run configuration and file hashes."""
        with sessions() as db:
            return _run(db, _get(db, AnalysisRunRow, run_id))

    @router.get("/run-inspection/{run_reference}")
    def inspect_run(run_reference: str) -> Payload:
        """Resolve the ID shown in the run list and load its saved diagnostics."""
        reference = run_reference.lower()
        with sessions() as db:
            if re.fullmatch(r"[0-9a-f]{8}", reference):
                # Eight hex digits define a contiguous range of UUIDs.
                matches = db.scalars(
                    select(AnalysisRunRow.id)
                    .join(DocumentRow)
                    .join(ProjectRow, ProjectRow.id == DocumentRow.project_id)
                    .where(
                        AnalysisRunRow.id.between(
                            UUID(hex=reference + "0" * 24), UUID(hex=reference + "f" * 24)
                        ),
                        ProjectRow.deleted_at.is_(None),
                    )
                    .limit(2)
                ).all()
                if len(matches) > 1:
                    raise ConflictError(
                        "ambiguous_run_id", "More than one run matches. Enter the full run ID."
                    )
                if not matches:
                    raise NotFoundError("No analysis run matches that ID.")
                run_id = matches[0]
            elif re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", reference):
                run_id = UUID(reference)
            else:
                raise AppError("invalid_run_id", "Enter an 8-character or full run ID.", "run_id")
            run = _get(db, AnalysisRunRow, run_id)
            document = _get(db, DocumentRow, run.document_id)
            return dict(run_report_data(db, run), document_name=document.filename)

    def run_report_data(db: Session, run: AnalysisRunRow) -> Payload:
        rows = db.execute(
            select(ClaimRow, VerdictRow)
            .join(VerdictRow)
            .where(VerdictRow.run_id == run.id)
            .order_by(ClaimRow.id)
        )
        traces = [
            dict(_trace(db, c, v, run), review_history=_history(db, c.id, run.id))
            for c, v in rows
        ]
        return dict(_run(db, run), claims=traces, summary=dict(total_claims=len(traces)))

    @router.get("/runs/{run_id}/report", response_model=None)
    def report(run_id: UUID, format: Literal["json", "html"] = "json") -> Payload | HTMLResponse:
        """Export the selected run and its run-specific review events."""
        with sessions() as db:
            run = _get(db, AnalysisRunRow, run_id)
            data = run_report_data(db, run)
            if format == "json":
                return data
            body = html.escape(json.dumps(jsonable_encoder(data), ensure_ascii=False, indent=2))
            return HTMLResponse(
                "<!doctype html><html lang='en'><meta charset='utf-8'>"
                "<title>Analysis report</title>"
                f"<h1>Analysis report</h1><pre>{body}</pre></html>"
            )

    return router
