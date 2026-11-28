"""Model ORM nhóm danh sách chờ (phần mở rộng P3): waitlist_entries, slot_offers.

Cột, ràng buộc, chỉ mục theo ERD (cập nhật 26/10/2026) và System Design mục 5.8. Module `waitlist`
là nơi duy nhất ghi hai bảng này; Scheduling Engine chỉ đọc lời mời đang giữ làm khoảng bận.
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Index,
    text,
)
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin
from app.db.enums import Channel, DayPart, OfferStatus, WaitlistStatus

OFFERED_SQL = "status = 'OFFERED'"
ACTIVE_SQL = "status = 'ACTIVE'"


class WaitlistEntry(CreatedAtMixin, Base):
    """Lượt chờ: bệnh nhân chờ một điều kiện đã kín (FR-WL-01)."""

    __tablename__ = "waitlist_entries"
    __table_args__ = (
        # Khoảng ngày tối đa 14 ngày (FR-WL-01)
        CheckConstraint("date_to >= date_from AND date_to - date_from <= 13", name="date_range"),
        # Một lịch chỉ lấp một lượt chờ
        Index(
            "uq_waitlist_entries_appointment_id",
            "appointment_id",
            unique=True,
            postgresql_where=text("appointment_id IS NOT NULL"),
        ),
        # Ghép lời mời theo thứ tự đăng ký; đếm lượt chờ của bệnh nhân
        Index("ix_waitlist_entries_active", "created_at", postgresql_where=text(ACTIVE_SQL)),
        Index(
            "ix_waitlist_entries_patient_active", "patient_id", postgresql_where=text(ACTIVE_SQL)
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    patient_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"))
    service_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("services.id", ondelete="RESTRICT")
    )
    doctor_id: Mapped[int | None] = mapped_column(  # NULL = bác sĩ bất kỳ
        BigInteger, ForeignKey("doctors.user_id", ondelete="RESTRICT")
    )
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    part_of_day: Mapped[DayPart] = mapped_column(Enum(DayPart, name="day_part"))
    status: Mapped[WaitlistStatus] = mapped_column(
        Enum(WaitlistStatus, name="waitlist_status"), server_default=text("'ACTIVE'")
    )
    channel: Mapped[Channel] = mapped_column(Enum(Channel, name="channel"))
    appointment_id: Mapped[int | None] = mapped_column(  # lịch đặt được nhờ lời mời
        BigInteger, ForeignKey("appointments.id", ondelete="RESTRICT")
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SlotOffer(CreatedAtMixin, Base):
    """Lời mời giữ khung 15 phút cho một lượt chờ (BR-12), kể cả lời mời đã kết thúc."""

    __tablename__ = "slot_offers"
    __table_args__ = (
        CheckConstraint("end_at > start_at", name="time_order"),
        # BR-12: hai lời mời đang giữ không chồng giờ trên cùng bác sĩ
        ExcludeConstraint(
            ("doctor_id", "="),
            (text("tstzrange(start_at, end_at, '[)')"), "&&"),
            name="excl_offer_overlap",
            using="gist",
            where=text(OFFERED_SQL),
        ),
        # Mỗi bệnh nhân, mỗi lượt chờ có tối đa một lời mời đang giữ (BR-12)
        Index(
            "uq_slot_offers_patient_offered",
            "patient_id",
            unique=True,
            postgresql_where=text(OFFERED_SQL),
        ),
        Index(
            "uq_slot_offers_entry_offered",
            "waitlist_entry_id",
            unique=True,
            postgresql_where=text(OFFERED_SQL),
        ),
        # Engine coi khung đang giữ là bận; tác vụ nền hết hạn lời mời
        Index(
            "ix_slot_offers_doctor_offered",
            "doctor_id",
            "start_at",
            postgresql_where=text(OFFERED_SQL),
        ),
        Index("ix_slot_offers_expires_offered", "expires_at", postgresql_where=text(OFFERED_SQL)),
        # Lời mời của một lượt chờ (không mời lại đúng khung đã mời)
        Index("ix_slot_offers_waitlist_entry_id", "waitlist_entry_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    waitlist_entry_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("waitlist_entries.id", ondelete="RESTRICT")
    )
    patient_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"))
    doctor_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("doctors.user_id", ondelete="RESTRICT")
    )
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[OfferStatus] = mapped_column(
        Enum(OfferStatus, name="offer_status"), server_default=text("'OFFERED'")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
