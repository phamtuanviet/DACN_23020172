"""Duyệt tự động mọi route: thiếu token → 401, sai vai trò → 403 (docs mục 12, NFR-06).

Phân quyền lớp 1 ở router chặn trước khi chạm database, nên test chạy không cần PostgreSQL.
"""

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.core.security import CurrentUser, get_current_user
from app.db.enums import UserRole
from app.main import create_app
from tests.conftest import TEST_NOW

TOKEN_EXPIRES = TEST_NOW + timedelta(minutes=30)
PATIENT = CurrentUser(id=1, role=UserRole.PATIENT, full_name="Lan", expires_at=TOKEN_EXPIRES)
DOCTOR = CurrentUser(id=2, role=UserRole.DOCTOR, full_name="Minh", expires_at=TOKEN_EXPIRES)
ADMIN_ONLY = "/api/v1/admin"


def _routes(prefix: str) -> list[tuple[str, str]]:
    """Liệt kê route qua OpenAPI (giao diện công khai), thay tham số đường dẫn bằng 1."""
    app = create_app(Settings(_env_file=None, app_env=Environment.DEVELOPMENT))
    return [
        (method.upper(), re.sub(r"\{[^}]+\}", "1", path))
        for path, operations in app.openapi()["paths"].items()
        if path.startswith(prefix)
        for method in operations
    ]


ADMIN_ROUTES = _routes(ADMIN_ONLY)


def test_admin_routes_are_discovered() -> None:
    # danh mục, ca làm, ngày nghỉ (Sprint 2); bác sĩ, lịch hẹn, hàng chờ hỗ trợ (Sprint 5)
    assert len(ADMIN_ROUTES) >= 20


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
def test_admin_route_without_token_returns_401(client: TestClient, method: str, path: str) -> None:
    response = client.request(method, path)
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
@pytest.mark.parametrize("user", [PATIENT, DOCTOR], ids=["patient", "doctor"])
def test_admin_route_rejects_other_roles_with_403(
    client: TestClient, method: str, path: str, user: CurrentUser
) -> None:
    client.app.dependency_overrides[get_current_user] = lambda: user  # type: ignore[attr-defined]
    response = client.request(method, path)
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


@pytest.mark.parametrize("user", [DOCTOR], ids=["doctor"])
def test_only_patients_reach_booking(client: TestClient, user: CurrentUser) -> None:
    client.app.dependency_overrides[get_current_user] = lambda: user  # type: ignore[attr-defined]
    assert client.post("/api/v1/appointments", json={}).status_code == 403


def test_booking_without_token_returns_401(client: TestClient) -> None:
    assert client.post("/api/v1/appointments", json={}).status_code == 401


ADMIN = CurrentUser(id=3, role=UserRole.ADMIN, full_name="Hà", expires_at=TOKEN_EXPIRES)
APPOINTMENT_ROUTES = _routes("/api/v1/appointments")
# Vai trò bị router chặn (lớp 1) ở từng route lịch hẹn (docs mục 4.6, 8.2)
APPOINTMENT_FORBIDDEN = [
    ("POST", "/api/v1/appointments", DOCTOR),
    ("POST", "/api/v1/appointments", ADMIN),
    ("GET", "/api/v1/appointments/me", DOCTOR),
    ("GET", "/api/v1/appointments/me", ADMIN),
    ("PATCH", "/api/v1/appointments/1/reschedule", DOCTOR),
    ("POST", "/api/v1/appointments/1/cancel", DOCTOR),
    ("PATCH", "/api/v1/appointments/1/status", PATIENT),
    ("PATCH", "/api/v1/appointments/1/note", PATIENT),
    ("PATCH", "/api/v1/appointments/1/note", ADMIN),  # quản trị chỉ xem ghi chú (docs mục 4.6)
    ("POST", "/api/v1/appointments/1/review", DOCTOR),  # chỉ bệnh nhân đánh giá (FR-RPT-02)
    ("POST", "/api/v1/appointments/1/review", ADMIN),
    # P3: xác nhận tham dự, mã check-in, thứ tự chờ chỉ dành cho chủ lịch
    ("POST", "/api/v1/appointments/1/attendance", DOCTOR),
    ("POST", "/api/v1/appointments/1/attendance", ADMIN),
    ("GET", "/api/v1/appointments/1/checkin-code", DOCTOR),
    ("GET", "/api/v1/appointments/1/checkin-code", ADMIN),
    ("GET", "/api/v1/appointments/1/queue", DOCTOR),
    ("GET", "/api/v1/appointments/1/queue", ADMIN),
]


def test_appointment_routes_are_discovered() -> None:
    # đặt, của tôi, chi tiết, đổi, hủy, đổi trạng thái, ghi chú sau khám, đánh giá;
    # P3: xác nhận tham dự, mã check-in, thứ tự chờ
    assert len(APPOINTMENT_ROUTES) == 11


@pytest.mark.parametrize(("method", "path"), APPOINTMENT_ROUTES)
def test_appointment_route_without_token_returns_401(
    client: TestClient, method: str, path: str
) -> None:
    response = client.request(method, path, json={})
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


@pytest.mark.parametrize(("method", "path", "user"), APPOINTMENT_FORBIDDEN)
def test_appointment_route_rejects_wrong_role_with_403(
    client: TestClient, method: str, path: str, user: CurrentUser
) -> None:
    client.app.dependency_overrides[get_current_user] = lambda: user  # type: ignore[attr-defined]
    response = client.request(method, path, json={})
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


AGENT_ROUTES = _routes("/api/v1/agent")


def test_agent_routes_are_discovered() -> None:
    assert len(AGENT_ROUTES) == 5  # trạng thái, chat, tải lại hội thoại, xác nhận, từ chối


@pytest.mark.parametrize(("method", "path"), AGENT_ROUTES)
def test_agent_route_without_token_returns_401(client: TestClient, method: str, path: str) -> None:
    response = client.request(method, path, json={})
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


@pytest.mark.parametrize(("method", "path"), AGENT_ROUTES)
@pytest.mark.parametrize("user", [DOCTOR, ADMIN], ids=["doctor", "admin"])
def test_agent_routes_are_for_patients_only(
    client: TestClient, method: str, path: str, user: CurrentUser
) -> None:
    """Chỉ bệnh nhân dùng Agent (FR-AGT-01); quản trị cũng không xác nhận đề xuất hộ."""
    client.app.dependency_overrides[get_current_user] = lambda: user  # type: ignore[attr-defined]
    response = client.request(method, path, json={})
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


DOCTOR_ROUTES = _routes("/api/v1/doctor/")


def test_doctor_routes_are_discovered() -> None:
    assert DOCTOR_ROUTES == [("GET", "/api/v1/doctor/schedule")]


@pytest.mark.parametrize(("method", "path"), DOCTOR_ROUTES)
def test_doctor_route_without_token_returns_401(client: TestClient, method: str, path: str) -> None:
    response = client.request(method, path)
    assert response.status_code == 401


@pytest.mark.parametrize(("method", "path"), DOCTOR_ROUTES)
@pytest.mark.parametrize("user", [PATIENT, ADMIN], ids=["patient", "admin"])
def test_doctor_routes_are_for_doctors_only(
    client: TestClient, method: str, path: str, user: CurrentUser
) -> None:
    """Lịch khám chỉ dành cho bác sĩ, và chỉ của chính mình (AC-09)."""
    client.app.dependency_overrides[get_current_user] = lambda: user  # type: ignore[attr-defined]
    response = client.request(
        method, path, params={"date_from": "2026-10-12", "date_to": "2026-10-12"}
    )
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


# ---------------------------------------------------------------------------- phần mở rộng P3
WAITLIST_ROUTES = _routes("/api/v1/waitlist")


def test_waitlist_routes_are_discovered() -> None:
    assert len(WAITLIST_ROUTES) == 5  # đăng ký, của tôi, hủy, nhận lời mời, bỏ qua lời mời


@pytest.mark.parametrize(("method", "path"), WAITLIST_ROUTES)
def test_waitlist_route_without_token_returns_401(
    client: TestClient, method: str, path: str
) -> None:
    response = client.request(method, path, json={})
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


@pytest.mark.parametrize(("method", "path"), WAITLIST_ROUTES)
@pytest.mark.parametrize("user", [DOCTOR, ADMIN], ids=["doctor", "admin"])
def test_waitlist_routes_are_for_patients_only(
    client: TestClient, method: str, path: str, user: CurrentUser
) -> None:
    """Danh sách chờ chỉ dành cho bệnh nhân; quản trị không đăng ký hộ (docs mục 4.6)."""
    client.app.dependency_overrides[get_current_user] = lambda: user  # type: ignore[attr-defined]
    response = client.request(method, path, json={})
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_event_stream_requires_login(client: TestClient) -> None:
    response = client.get("/api/v1/events")
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


PUBLIC_P3 = [
    ("POST", "/api/v1/attendance/view"),
    ("POST", "/api/v1/attendance/confirm"),
    ("POST", "/api/v1/attendance/decline"),
]


@pytest.mark.parametrize(("method", "path"), PUBLIC_P3)
def test_attendance_links_work_without_login_but_need_a_signed_token(
    client: TestClient, method: str, path: str
) -> None:
    """Trang mở từ email không cần đăng nhập (UC23); token sai bị từ chối trước khi chạm database
    (BR-13), không lộ lý do."""
    response = client.request(method, path, json={"token": "A1.1.1790000000.SAITOKEN"})
    assert response.status_code == 400
    assert response.json()["code"] == "LINK_INVALID"
