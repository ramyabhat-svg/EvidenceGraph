"""Export captured policy inputs for one explicitly selected dev run."""

import argparse
import json
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from persistence.models import AnalysisRunRow, DocumentRow, VerdictRow
from persistence.session import get_session_factory


def export_dev_inputs(
    session: Session,
    run_id: UUID,
    *,
    split_manifest: dict[str, str] | None = None,
) -> list[dict[str, object]]:
    """Read a complete snapshot for a run; reject historical or partial captures."""
    run = session.get(AnalysisRunRow, run_id)
    if run is None:
        raise ValueError("Unknown analysis run.")
    if run.configuration.get("calibration_status") == "synthetic_only":
        raise ValueError("Synthetic fixture verdicts cannot calibrate the engineering policy.")
    document = session.get(DocumentRow, run.document_id)
    if document is None or document.status != "complete":
        raise ValueError("The run's document must be complete.")
    if split_manifest is not None:
        snapshot = run.configuration.get("evidence_snapshot")
        if (
            split_manifest.get(document.file_hash) != "dev"
            or not snapshot
            or any(split_manifest.get(file_hash) != "dev" for file_hash in snapshot.values())
        ):
            raise ValueError("The run and every evidence file must belong to the frozen dev split.")
    verdicts = session.scalars(
        select(VerdictRow).where(VerdictRow.run_id == run_id).order_by(VerdictRow.claim_id)
    ).all()
    if not verdicts or any(row.policy_inputs is None for row in verdicts):
        raise ValueError("Run has no complete policy input capture; use a fresh engineering run.")
    return [
        {
            **row.policy_inputs,
            "claim_id": str(row.claim_id),
            "document_id": str(document.id),
            "pdf_sha256": document.file_hash,
            "analysis_run_id": str(run_id),
            "policy_version": row.policy_version,
            "expected_verdict": row.status,
            "expected_reason": row.reason,
            "split": "dev",
        }
        for row in verdicts
        if row.policy_inputs is not None
    ]


def main() -> None:
    """Export a run whose document is assigned to the development split."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev-run-id", required=True, type=UUID)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--split-manifest",
        required=True,
        type=Path,
        help="Frozen JSON mapping each PDF or CSV SHA-256 to its split.",
    )
    args = parser.parse_args()
    manifest = json.loads(args.split_manifest.read_text(encoding="utf8"))
    with get_session_factory()() as session:
        rows = export_dev_inputs(session, args.dev_run_id, split_manifest=manifest)
    with args.output.open("x", encoding="utf-8") as destination:
        for row in rows:
            destination.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
