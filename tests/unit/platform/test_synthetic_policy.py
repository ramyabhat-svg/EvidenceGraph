"""Regression checks for the separate synthetic fixture policy."""

import pytest

from domain.entities import VerdictStatus
from domain.schemas import CheckResult
from worker.extraction.slots import parse_all_numeric_slots
from worker.orchestration.synthetic_policy import decide_fixture


@pytest.mark.parametrize(
    ("outcomes", "expected"),
    [
        ([CheckResult.MATCH], VerdictStatus.SUPPORTED),
        ([CheckResult.MATCH, CheckResult.INCOMPARABLE], VerdictStatus.PARTIALLY_SUPPORTED),
        ([CheckResult.MISMATCH], VerdictStatus.CONTRADICTED),
        ([CheckResult.INCOMPARABLE], VerdictStatus.NEEDS_REVIEW),
    ],
)
def test_fixture_verdict_uses_numeric_results(
    outcomes: list[CheckResult], expected: VerdictStatus,
) -> None:
    assert decide_fixture(outcomes, claim_low_quality=False).status is expected
    assert decide_fixture(outcomes, claim_low_quality=True).status is VerdictStatus.NEEDS_REVIEW


def test_latency_comparator_does_not_attach_to_accuracy() -> None:
    accuracy, latency = parse_all_numeric_slots(
        "On the held-out test split, AtlasNet achieved 90% accuracy on CivicScenes-2 "
        "and reduced median inference latency by 35% relative to the BaselineNet model."
    )
    assert accuracy.dataset == "CivicScenes-2"
    assert accuracy.entity == "AtlasNet"
    assert accuracy.comparison_basis is None
    assert latency.comparison_basis == "BaselineNet"
