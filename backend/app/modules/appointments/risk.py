"""Điểm nguy cơ vắng mặt (FR-ATT-03, BR-14, docs mục 5.10): hàm thuần, minh bạch, không I/O.

p = σ(w₀ + Σ wᵢ·xᵢ) với năm đặc trưng dễ giải thích. Nhãn chỉ giúp quản trị ưu tiên gọi điện xác
nhận: luôn kèm lý do, chỉ quản trị thấy, không tham gia quy tắc nào khác (không tự hủy, không hạn
chế đặt lịch). Trọng số ước bằng `fit_weights` (hồi quy logistic bằng gradient descent, không thêm
thư viện) qua lệnh `python -m app.cli fit-no-show`, rồi ghi vào cấu hình `NO_SHOW_WEIGHTS`.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time
from enum import StrEnum

from app.core.timeutil import to_local

FEATURES: tuple[str, ...] = ("prior_rate", "lead_days", "unconfirmed", "first_visit", "edge_slot")
# Tiên nghiệm Beta(1, 9) cho tỷ lệ vắng mặt: người mới khám 1 lần mà vắng không thành 100%.
PRIOR_NO_SHOW, PRIOR_ATTENDED = 1.0, 9.0
EDGE_BEFORE, EDGE_FROM = time(8, 0), time(16, 0)
REASON_MIN = 0.25  # phần đóng góp nhỏ hơn thì không nêu thành lý do
MAX_REASONS = 3


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


@dataclass(frozen=True, slots=True)
class RiskInputs:
    """Dữ liệu của một lịch Đã đặt, tính tại thời điểm xem."""

    prior_no_show: int  # số lần vắng mặt trước đây
    prior_attended: int  # số lần đã đến (Đã đến, Đã khám) trước đây
    lead_days: float  # đặt trước bao nhiêu ngày
    confirmed: bool  # đã bấm "Tôi sẽ đến"
    start_at: datetime


@dataclass(frozen=True, slots=True)
class RiskResult:
    level: RiskLevel
    probability: float
    reasons: list[str]


def inputs_for(
    *,
    prior_no_show: int,
    prior_attended: int,
    created_at: datetime,
    start_at: datetime,
    confirmed: bool,
) -> RiskInputs:
    lead = max(0.0, (start_at - created_at).total_seconds() / 86_400)
    return RiskInputs(prior_no_show, prior_attended, lead, confirmed, start_at)


def features(inputs: RiskInputs) -> dict[str, float]:
    visits = inputs.prior_no_show + inputs.prior_attended
    local_start = to_local(inputs.start_at).time()
    return {
        "prior_rate": (inputs.prior_no_show + PRIOR_NO_SHOW)
        / (visits + PRIOR_NO_SHOW + PRIOR_ATTENDED),
        "lead_days": math.log1p(inputs.lead_days),
        "unconfirmed": 0.0 if inputs.confirmed else 1.0,
        "first_visit": 1.0 if visits == 0 else 0.0,
        "edge_slot": 1.0 if local_start < EDGE_BEFORE or local_start >= EDGE_FROM else 0.0,
    }


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1 / (1 + math.exp(-value))
    exp = math.exp(value)
    return exp / (1 + exp)


def probability(values: Mapping[str, float], weights: Mapping[str, float]) -> float:
    logit = weights.get("intercept", 0.0) + sum(
        weights.get(name, 0.0) * values[name] for name in FEATURES
    )
    return _sigmoid(logit)


def _risk_phrase(name: str, inputs: RiskInputs) -> str | None:
    visits = inputs.prior_no_show + inputs.prior_attended
    if name == "prior_rate" and inputs.prior_no_show > 0:
        return f"đã vắng {inputs.prior_no_show}/{visits} lần hẹn trước"
    if name == "lead_days" and inputs.lead_days >= 7:
        return f"đặt trước {int(inputs.lead_days)} ngày"
    if name == "unconfirmed":
        return "chưa xác nhận sẽ đến"
    if name == "first_visit":
        return "lần đầu khám tại phòng khám"
    if name == "edge_slot":
        return "khung giờ sớm hoặc muộn trong ngày"
    return None


def _protective(inputs: RiskInputs) -> list[str]:
    visits = inputs.prior_no_show + inputs.prior_attended
    phrases: list[str] = []
    if inputs.confirmed:
        phrases.append("đã xác nhận sẽ đến")
    if visits >= 2 and inputs.prior_no_show == 0:
        phrases.append(f"chưa vắng lần nào trong {visits} lần hẹn trước")
    if inputs.lead_days <= 2:
        phrases.append("đặt gần ngày khám")
    return phrases


def no_show_risk(
    inputs: RiskInputs, weights: Mapping[str, float], thresholds: tuple[float, float]
) -> RiskResult:
    """Nhãn Thấp, Vừa, Cao kèm lý do (AC-26). Nhãn Cao, Vừa nêu yếu tố làm tăng nguy cơ trước;
    nhãn Thấp nêu yếu tố làm giảm nguy cơ trước."""
    values = features(inputs)
    p = probability(values, weights)
    medium, high = thresholds
    level = RiskLevel.HIGH if p >= high else RiskLevel.MEDIUM if p >= medium else RiskLevel.LOW
    contributions = sorted(
        ((weights.get(name, 0.0) * values[name], name) for name in FEATURES), reverse=True
    )
    risky = [
        phrase
        for amount, name in contributions
        if amount >= REASON_MIN and (phrase := _risk_phrase(name, inputs)) is not None
    ]
    protective = _protective(inputs)
    ordered = risky + protective if level is not RiskLevel.LOW else protective + risky
    reasons = ordered[:MAX_REASONS] or ["không có yếu tố nguy cơ đáng kể"]
    return RiskResult(level, round(p, 3), reasons)


# ---------------------------------------------------------------------------- ước trọng số
def fit_weights(
    samples: Sequence[tuple[RiskInputs, bool]],
    *,
    epochs: int = 3000,
    learning_rate: float = 0.3,
    l2: float = 0.001,
) -> dict[str, float]:
    """Hồi quy logistic bằng gradient descent trên toàn bộ mẫu (vài trăm lịch nên chạy tức thì).
    Nhãn True là vắng mặt."""
    rows = [(features(inputs), 1.0 if no_show else 0.0) for inputs, no_show in samples]
    names: tuple[str, ...] = ("intercept", *FEATURES)
    weights: dict[str, float] = dict.fromkeys(names, 0.0)
    if not rows:
        return weights
    size = len(rows)
    for _ in range(epochs):
        gradient: dict[str, float] = dict.fromkeys(names, 0.0)
        for values, label in rows:
            error = probability(values, weights) - label
            gradient["intercept"] += error
            for name in FEATURES:
                gradient[name] += error * values[name]
        for name in names:
            penalty = 0.0 if name == "intercept" else l2 * weights[name]
            weights[name] -= learning_rate * (gradient[name] / size + penalty)
    return {name: round(value, 3) for name, value in weights.items()}


def auc(scores: Sequence[float], labels: Sequence[bool]) -> float | None:
    """Diện tích dưới đường ROC: xác suất một lịch vắng mặt có điểm cao hơn một lịch đã đến."""
    positives = [s for s, label in zip(scores, labels, strict=True) if label]
    negatives = [s for s, label in zip(scores, labels, strict=True) if not label]
    if not positives or not negatives:
        return None
    wins = sum(1.0 if p > n else 0.5 if p == n else 0.0 for p in positives for n in negatives)
    return round(wins / (len(positives) * len(negatives)), 3)
