"""giá trị enum cho phần mở rộng P3: CONFIRM_ATTENDANCE, WAITLIST_OFFER, WAITLIST

Tách riêng khỏi migration tạo bảng: giá trị thêm bằng ALTER TYPE … ADD VALUE chỉ dùng được sau khi
transaction của nó commit (env.py chạy mỗi migration một transaction, System Design mục 7.3).
PostgreSQL không xóa được giá trị enum, nên downgrade không làm gì. Code cũ vẫn chạy chừng nào chưa
có dòng nào mang các giá trị này; rollback code về bản chưa có P3 sau khi đã có dữ liệu P3 thì dọn
các dòng đó trước (deploy/README.md, mục Rollback).

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-26 09:00:00+07:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_VALUES = (
    ("history_action", "CONFIRM_ATTENDANCE"),  # bệnh nhân xác nhận sẽ đến (UC23)
    ("notification_type", "WAITLIST_OFFER"),  # email lời mời của danh sách chờ (UC21)
    ("proposal_type", "WAITLIST"),  # đề xuất đăng ký chờ của Agent (FR-WL-04)
)


def upgrade() -> None:
    for enum_name, value in NEW_VALUES:
        op.execute(f"ALTER TYPE {enum_name} ADD VALUE IF NOT EXISTS '{value}'")


def downgrade() -> None:
    # Không xóa được giá trị enum; dòng mang giá trị mới do downgrade của 0003 dọn.
    pass
