"""danh sách chờ, lời mời giữ khung, xác nhận tham dự (phần mở rộng P3)

Theo ERD cập nhật 26/10/2026 và System Design mục 5.8, 5.10. Chỉ thêm (expand, mục 7.3): 2 bảng,
3 enum, cột cho phép NULL, nới NOT NULL của `notifications.appointment_id` và CHECK của
`agent_proposals`. Bản code trước đó vẫn chạy được với schema này chừng nào chưa có dữ liệu P3
(dòng mang giá trị enum của 0002); xem deploy/README.md, mục Rollback. Exclusion constraint,
partial index và enum viết tường minh vì autogenerate không phát hiện đầy đủ.

Khóa: ADD COLUMN lấy ACCESS EXCLUSIVE trên `appointments`, `notifications`; FK và CHECK mới trên
`notifications` quét toàn bảng; mọi khóa giữ tới hết migration (mỗi migration một transaction).
`lock_timeout` 5 giây: có transaction dài đang giữ bảng thì migration lỗi ngay, deploy dừng và bản
cũ vẫn chạy, thay vì xếp hàng chặn các truy vấn khác. Trước production: sao lưu thủ công và chạy
thử trên staging (System Design mục 7.3).

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-26 09:10:00+07:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ENUMS: dict[str, tuple[str, ...]] = {
    "day_part": ("MORNING", "AFTERNOON", "EVENING", "ANY"),
    "waitlist_status": ("ACTIVE", "FULFILLED", "CANCELLED", "EXPIRED"),
    "offer_status": ("OFFERED", "ACCEPTED", "DECLINED", "EXPIRED"),
}


def _enum(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(*ENUMS[name], name=name, create_type=False)


def _channel() -> postgresql.ENUM:
    return postgresql.ENUM(name="channel", create_type=False)


def _fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    referred_table = target.split(".")[0]
    return sa.ForeignKeyConstraint(
        [column], [target], name=op.f(f"fk_{table}_{column}_{referred_table}"), ondelete="RESTRICT"
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    bind = op.get_bind()
    for name, values in ENUMS.items():
        postgresql.ENUM(*values, name=name).create(bind, checkfirst=False)

    # ------------------------------------------------------------------ danh sách chờ
    op.create_table(
        "waitlist_entries",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("patient_id", sa.BigInteger(), nullable=False),
        sa.Column("service_id", sa.BigInteger(), nullable=False),
        sa.Column("doctor_id", sa.BigInteger(), nullable=True),
        sa.Column("date_from", sa.Date(), nullable=False),
        sa.Column("date_to", sa.Date(), nullable=False),
        sa.Column("part_of_day", _enum("day_part"), nullable=False),
        sa.Column(
            "status", _enum("waitlist_status"), server_default=sa.text("'ACTIVE'"), nullable=False
        ),
        sa.Column("channel", _channel(), nullable=False),
        sa.Column("appointment_id", sa.BigInteger(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "date_to >= date_from AND date_to - date_from <= 13",
            name=op.f("ck_waitlist_entries_date_range"),
        ),
        _fk("waitlist_entries", "patient_id", "users.id"),
        _fk("waitlist_entries", "service_id", "services.id"),
        _fk("waitlist_entries", "doctor_id", "doctors.user_id"),
        _fk("waitlist_entries", "appointment_id", "appointments.id"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_waitlist_entries")),
    )
    op.create_index(
        "uq_waitlist_entries_appointment_id",
        "waitlist_entries",
        ["appointment_id"],
        unique=True,
        postgresql_where=sa.text("appointment_id IS NOT NULL"),
    )
    op.create_index(
        "ix_waitlist_entries_active",
        "waitlist_entries",
        ["created_at"],
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index(
        "ix_waitlist_entries_patient_active",
        "waitlist_entries",
        ["patient_id"],
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )

    op.create_table(
        "slot_offers",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("waitlist_entry_id", sa.BigInteger(), nullable=False),
        sa.Column("patient_id", sa.BigInteger(), nullable=False),
        sa.Column("doctor_id", sa.BigInteger(), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "status", _enum("offer_status"), server_default=sa.text("'OFFERED'"), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("end_at > start_at", name=op.f("ck_slot_offers_time_order")),
        _fk("slot_offers", "waitlist_entry_id", "waitlist_entries.id"),
        _fk("slot_offers", "patient_id", "users.id"),
        _fk("slot_offers", "doctor_id", "doctors.user_id"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_slot_offers")),
    )
    # BR-12 (ERD mục 5.1): hai lời mời đang giữ không chồng giờ trên cùng bác sĩ.
    op.execute(
        """
        ALTER TABLE slot_offers
          ADD CONSTRAINT excl_offer_overlap EXCLUDE USING gist (
            doctor_id WITH =,
            tstzrange(start_at, end_at, '[)') WITH &&
          ) WHERE (status = 'OFFERED')
        """
    )
    op.create_index(
        "uq_slot_offers_patient_offered",
        "slot_offers",
        ["patient_id"],
        unique=True,
        postgresql_where=sa.text("status = 'OFFERED'"),
    )
    op.create_index(
        "uq_slot_offers_entry_offered",
        "slot_offers",
        ["waitlist_entry_id"],
        unique=True,
        postgresql_where=sa.text("status = 'OFFERED'"),
    )
    op.create_index(
        "ix_slot_offers_doctor_offered",
        "slot_offers",
        ["doctor_id", "start_at"],
        postgresql_where=sa.text("status = 'OFFERED'"),
    )
    op.create_index(
        "ix_slot_offers_expires_offered",
        "slot_offers",
        ["expires_at"],
        postgresql_where=sa.text("status = 'OFFERED'"),
    )
    op.create_index("ix_slot_offers_waitlist_entry_id", "slot_offers", ["waitlist_entry_id"])

    # ------------------------------------------------------------------ cột, ràng buộc bổ sung
    op.add_column(
        "appointments",
        sa.Column("attendance_confirmed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_appointment_history_freed",
        "appointment_history",
        ["created_at"],
        postgresql_where=sa.text("action IN ('CANCEL', 'RESCHEDULE')"),
    )

    op.add_column("notifications", sa.Column("slot_offer_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_notifications_slot_offer_id_slot_offers"),
        "notifications",
        "slot_offers",
        ["slot_offer_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.alter_column("notifications", "appointment_id", existing_type=sa.BigInteger(), nullable=True)
    op.create_check_constraint(
        op.f("ck_notifications_one_target"),
        "notifications",
        "(appointment_id IS NULL) <> (slot_offer_id IS NULL)",
    )

    op.drop_constraint(
        op.f("ck_agent_proposals_appointment_required"), "agent_proposals", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_agent_proposals_appointment_required"),
        "agent_proposals",
        "type IN ('BOOK', 'WAITLIST') OR appointment_id IS NOT NULL",
    )


def downgrade() -> None:
    # Đề xuất WAITLIST và email lời mời không còn chỗ đứng trong schema cũ: xóa trước khi siết lại
    # ràng buộc. Giá trị enum thêm ở 0002 không xóa được (PostgreSQL), nên để nguyên.
    op.execute("DELETE FROM agent_proposals WHERE type = 'WAITLIST'")
    op.drop_constraint(
        op.f("ck_agent_proposals_appointment_required"), "agent_proposals", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_agent_proposals_appointment_required"),
        "agent_proposals",
        "type = 'BOOK' OR appointment_id IS NOT NULL",
    )

    op.execute("DELETE FROM notifications WHERE slot_offer_id IS NOT NULL")
    op.drop_constraint(op.f("ck_notifications_one_target"), "notifications", type_="check")
    op.alter_column(
        "notifications", "appointment_id", existing_type=sa.BigInteger(), nullable=False
    )
    op.drop_constraint(
        op.f("fk_notifications_slot_offer_id_slot_offers"), "notifications", type_="foreignkey"
    )
    op.drop_column("notifications", "slot_offer_id")

    op.drop_index("ix_appointment_history_freed", table_name="appointment_history")
    # Dòng nhật ký "xác nhận sẽ đến" mang giá trị enum code cũ không đọc được: xóa cùng cột của nó
    # (mất các dòng nhật ký này, như hai lệnh DELETE ở trên).
    op.execute("DELETE FROM appointment_history WHERE action = 'CONFIRM_ATTENDANCE'")
    op.drop_column("appointments", "attendance_confirmed_at")

    op.drop_table("slot_offers")
    op.drop_table("waitlist_entries")
    bind = op.get_bind()
    for name in reversed(list(ENUMS)):
        postgresql.ENUM(name=name).drop(bind, checkfirst=False)
