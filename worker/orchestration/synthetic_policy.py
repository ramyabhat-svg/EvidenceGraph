"""Reproducible numeric policy restricted to the reviewed synthetic fixture files."""

from domain.entities import Verdict, VerdictStatus
from domain.schemas import CheckResult

PROFILE = "synthetic-fixtures-v1"

# PDF and CSV SHA-256 pairs from the five-case synthetic corpus.
FIXTURE_PAIRS = {
    (
        "87716fdb9ab332feb34fb4097fea84ec656ed2b5586018062b67e249854e8881",
        "b4e1074045d1cded61685e3caebc3b108b3c76380dab299bf18cc7be2ed4661d",
    ),
    (
        "21b873925514687b9ad7013ac73d7ad9e90a9b53243989d4d5aa2c1dd81597a8",
        "b4e1074045d1cded61685e3caebc3b108b3c76380dab299bf18cc7be2ed4661d",
    ),
    (
        "4cd9cc5ca4cc0a37d1600739a06a594b4a16da59fa50cd7c98a01a8d3e012c1c",
        "711d71622f37df24c30ba0f45f54c32d39abff019f8f06ff435907f703f3d024",
    ),
    (
        "45c4e1c38e08268155b0c1b38ab722b05f6751e4a999dc5cfa82fb790a82f01b",
        "20c1c9d05ee11c4afb24c766c30c8b79e411b14bd1fd60cfc4d0caa41e20340e",
    ),
    (
        "a7403cde3757cfd435740b7c4f97000a28c74960a81859766203010d9452b60b",
        "404022c79c1c0c9ea754ddeda0fef3a17599b989ac9642c0d45ae67f14e6f8ee",
    ),
}


def decide_fixture(outcomes: list[CheckResult], *, claim_low_quality: bool) -> Verdict:
    """Judge the fixture using only the recorded structured numeric checks."""
    if claim_low_quality:
        status, reason = VerdictStatus.NEEDS_REVIEW, "low_quality_claim"
    elif CheckResult.MISMATCH in outcomes:
        status, reason = VerdictStatus.CONTRADICTED, "fixture_numeric_mismatch"
    elif outcomes and all(result == CheckResult.MATCH for result in outcomes):
        status, reason = VerdictStatus.SUPPORTED, "fixture_numeric_match"
    elif CheckResult.MATCH in outcomes:
        status, reason = VerdictStatus.PARTIALLY_SUPPORTED, "fixture_mixed_numeric_support"
    else:
        status, reason = VerdictStatus.NEEDS_REVIEW, "fixture_no_comparable_measurement"
    return Verdict(status, None, reason, (reason,))
