from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from worker.orchestration.workflow import build_traces


def test_simple_match_demo_returns_supported_from_pdf_and_csv():
    root = Path(__file__).resolve().parents[2]
    document = SimpleNamespace(
        id=str(uuid4()),
        project_id=str(uuid4()),
        pdf_path="01_simple_match.pdf",
        pdf_hash="01-simple-match-pdf",
    )
    companion = SimpleNamespace(
        storage_path="01_simple_match.csv",
        file_hash="01-simple-match-csv",
    )
    run = SimpleNamespace(id=str(uuid4()))

    page_count, traces = build_traces(document, companion, run, root)

    assert page_count == 1
    target = next(trace for trace in traces if "90%" in trace["claim_text"])
    assert len(target["numeric_slots"]) == 1
    assert target["numeric_slots"][0]["value"] == "90"
    assert target["verdict"]["verdict_status"] == "Supported"
    matching_ids = {
        check["evidence_id"]
        for check in target["numeric_checks"]
        if check["result"] == "match"
    }
    assert any(
        evidence["evidence_id"] in matching_ids
        and evidence["source_anchor"]["element_type"] in {"table_row", "csv_row"}
        for evidence in target["retrieved_evidence"]
    )
