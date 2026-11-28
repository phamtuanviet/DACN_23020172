"""Điểm nguy cơ vắng mặt (FR-ATT-03, BR-14, AC-26): nhãn luôn kèm lý do; ước trọng số hội tụ."""

import random
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.config import DEFAULT_NO_SHOW_WEIGHTS
from app.modules.appointments.risk import (
    RiskInputs,
    RiskLevel,
    auc,
    features,
    fit_weights,
    inputs_for,
    no_show_risk,
    probability,
)

VN = ZoneInfo("Asia/Ho_Chi_Minh")
START = datetime(2026, 10, 20, 9, 0, tzinfo=VN)
THRESHOLDS = (0.15, 0.35)


def risk(**overrides: object) -> RiskInputs:
    values: dict[str, object] = {
        "prior_no_show": 0,
        "prior_attended": 4,
        "lead_days": 3.0,
        "confirmed": False,
        "start_at": START,
    }
    values.update(overrides)
    return RiskInputs(**values)  # type: ignore[arg-type]


def test_habitual_no_show_who_has_not_confirmed_is_high_risk_with_reasons() -> None:
    result = no_show_risk(
        risk(prior_no_show=2, prior_attended=1, lead_days=21), DEFAULT_NO_SHOW_WEIGHTS, THRESHOLDS
    )
    assert result.level is RiskLevel.HIGH
    assert "đã vắng 2/3 lần hẹn trước" in result.reasons
    assert "chưa xác nhận sẽ đến" in result.reasons
    assert len(result.reasons) <= 3


def test_reliable_patient_who_confirmed_is_low_risk_with_protective_reasons() -> None:
    result = no_show_risk(
        risk(prior_attended=5, confirmed=True, lead_days=1), DEFAULT_NO_SHOW_WEIGHTS, THRESHOLDS
    )
    assert result.level is RiskLevel.LOW
    assert result.reasons[0] == "đã xác nhận sẽ đến"
    assert "chưa vắng lần nào trong 5 lần hẹn trước" in result.reasons


def test_every_label_comes_with_at_least_one_reason() -> None:
    for confirmed in (True, False):
        for prior_no_show in (0, 1, 3):
            result = no_show_risk(
                risk(prior_no_show=prior_no_show, confirmed=confirmed),
                DEFAULT_NO_SHOW_WEIGHTS,
                THRESHOLDS,
            )
            assert result.reasons
            assert 0 < result.probability < 1


def test_confirming_lowers_the_risk() -> None:
    weights = DEFAULT_NO_SHOW_WEIGHTS
    before = probability(features(risk(confirmed=False)), weights)
    after = probability(features(risk(confirmed=True)), weights)
    assert after < before


def test_one_missed_visit_is_smoothed_not_one_hundred_percent() -> None:
    assert features(risk(prior_no_show=1, prior_attended=0))["prior_rate"] < 0.2


def test_inputs_for_measures_lead_time_in_days() -> None:
    inputs = inputs_for(
        prior_no_show=0,
        prior_attended=0,
        created_at=START - timedelta(days=6, hours=12),
        start_at=START,
        confirmed=False,
    )
    assert inputs.lead_days == 6.5
    assert features(inputs)["first_visit"] == 1.0


def test_fit_weights_learns_that_confirmation_matters() -> None:
    """Dữ liệu tổng hợp: người xác nhận ít vắng hơn hẳn; trọng số học được phải phản ánh điều đó và
    xếp hạng tốt hơn ngẫu nhiên."""
    rng = random.Random(7)
    samples: list[tuple[RiskInputs, bool]] = []
    for _ in range(400):
        confirmed = rng.random() < 0.5
        inputs = risk(confirmed=confirmed, lead_days=rng.uniform(0, 14))
        samples.append((inputs, rng.random() < (0.05 if confirmed else 0.35)))
    weights = fit_weights(samples, epochs=800)
    assert weights["unconfirmed"] > 1.0
    scores = [probability(features(i), weights) for i, _ in samples]
    score = auc(scores, [label for _, label in samples])
    assert score is not None and score > 0.65


def test_auc_needs_both_outcomes() -> None:
    assert auc([0.1, 0.2], [False, False]) is None
    assert auc([0.9, 0.1], [True, False]) == 1.0
