"""Dữ liệu giả cho development/staging (docs mục 7.5). Bị chặn khi APP_ENV=production.

Tên bác sĩ, dịch vụ, giá khớp với thiết kế giao diện để demo nhất quán. Mọi mốc thời gian tính
tương đối so với ngày chạy seed; dữ liệu ngẫu nhiên dùng seed cố định nên chạy lại ra kết quả như
cũ. Lịch hẹn mẫu đặt, đổi, hủy, cập nhật trạng thái qua chính AppointmentService nên tuân theo
mọi quy tắc nghiệp vụ và có lịch sử thay đổi như dữ liệu thật; đánh giá mẫu cũng gửi qua
ReportService.
"""

import contextlib
import heapq
import itertools
import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.actor import Actor
from app.core.clock import Clock
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import hash_password_async
from app.core.timeutil import local_datetime, to_local
from app.db.enums import AppointmentStatus, Channel, Gender, UserRole
from app.db.models.appointments import Appointment, Notification, Review
from app.db.models.catalog import DoctorService, Service, Specialty
from app.db.models.schedule import Shift, TimeOff
from app.db.models.users import Doctor, PatientProfile, User

if TYPE_CHECKING:  # module nghiệp vụ chỉ nạp khi seed lịch hẹn
    from app.modules.appointments.schemas import AppointmentOut

# Mật khẩu chung của tài khoản @demo.local CHỈ ở development. Staging công khai trên Internet nên
# lệnh seed hỏi mật khẩu khi chạy, không dùng giá trị nằm trong repo (gồm cả tài khoản quản trị).
DEMO_PASSWORD = "Demo12345"
RANDOM_SEED = 20261010

SPECIALTIES: list[tuple[str, str]] = [
    ("Nội tổng quát", "Sức khỏe chung của người lớn: sốt, ho, đau đầu, huyết áp, khám định kỳ."),
    ("Da liễu", "Bệnh về da, tóc, móng: mụn, dị ứng, viêm da, nấm da."),
    ("Nhi", "Trẻ dưới 16 tuổi: sốt, ho, tiêu hóa, dinh dưỡng, tư vấn tiêm chủng."),
    ("Tai Mũi Họng", "Viêm họng, viêm xoang, nghẹt mũi, ù tai."),
    ("Răng Hàm Mặt", "Khám răng, cạo vôi, trám răng sâu."),
    ("Mắt", "Đo thị lực, khô mắt, đỏ mắt, mỏi mắt."),
]


@dataclass(frozen=True)
class ServiceSeed:
    specialty: str
    name: str
    scope: str
    duration_min: int
    price_vnd: int
    is_active: bool = True


SERVICES: list[ServiceSeed] = [
    ServiceSeed(
        "Nội tổng quát",
        "Khám nội tổng quát",
        "Triệu chứng thường gặp ở người lớn: sốt, ho, đau đầu, mệt mỏi, đau bụng, tăng huyết áp. "
        "Không gồm cấp cứu và nội soi.",
        20,
        200_000,
    ),
    ServiceSeed(
        "Nội tổng quát",
        "Khám sức khỏe định kỳ",
        "Đo huyết áp, chỉ số cơ thể, khám tổng quát và tư vấn lối sống. "
        "Xét nghiệm do bác sĩ chỉ định khi cần, tính phí riêng.",
        45,
        650_000,
    ),
    ServiceSeed(
        "Nội tổng quát",
        "Tư vấn tăng huyết áp",
        "Theo dõi huyết áp, điều chỉnh thuốc và chế độ sinh hoạt cho người đã được chẩn đoán.",
        20,
        220_000,
    ),
    ServiceSeed(
        "Nội tổng quát",
        "Tư vấn tiểu đường",
        "Theo dõi đường huyết, điều chỉnh điều trị, tư vấn ăn uống cho người đã được chẩn đoán.",
        30,
        250_000,
    ),
    ServiceSeed(
        "Da liễu",
        "Khám da liễu tổng quát",
        "Các vấn đề về da, tóc, móng: nổi mẩn, ngứa, dị ứng da, mụn, nấm da. "
        "Không gồm thủ thuật thẩm mỹ, laser.",
        20,
        250_000,
    ),
    ServiceSeed(
        "Da liễu",
        "Tư vấn trị mụn",
        "Mụn trứng cá, mụn viêm, thâm sau mụn; lên phác đồ chăm sóc da.",
        30,
        300_000,
    ),
    ServiceSeed(
        "Da liễu",
        "Khám viêm da cơ địa",
        "Chàm, viêm da cơ địa tái phát, da khô ngứa kéo dài.",
        20,
        250_000,
    ),
    ServiceSeed(
        "Da liễu",
        "Laser trị nám",
        "Điều trị nám, tàn nhang bằng laser theo liệu trình.",
        45,
        1_200_000,
        is_active=False,  # đã ẩn: minh họa dịch vụ chỉ ẩn được, không xóa (FR-CAT-05)
    ),
    ServiceSeed(
        "Nhi",
        "Khám nhi tổng quát",
        "Trẻ dưới 16 tuổi: sốt, ho, sổ mũi, tiêu chảy, phát ban; theo dõi tăng trưởng.",
        20,
        220_000,
    ),
    ServiceSeed(
        "Nhi",
        "Tư vấn dinh dưỡng trẻ em",
        "Trẻ biếng ăn, chậm tăng cân, thừa cân; xây dựng chế độ ăn theo độ tuổi.",
        30,
        250_000,
    ),
    ServiceSeed(
        "Nhi",
        "Tư vấn tiêm chủng",
        "Tư vấn lịch tiêm chủng theo độ tuổi và tiền sử của trẻ. Không gồm tiêm vắc xin.",
        15,
        220_000,
    ),
    ServiceSeed(
        "Tai Mũi Họng",
        "Khám tai mũi họng",
        "Đau họng, viêm họng, nghẹt mũi, viêm xoang, ù tai, đau tai.",
        15,
        200_000,
    ),
    ServiceSeed(
        "Tai Mũi Họng",
        "Nội soi tai mũi họng",
        "Nội soi kiểm tra tai, mũi, họng khi cần quan sát kỹ hơn khám thông thường.",
        30,
        350_000,
    ),
    ServiceSeed(
        "Tai Mũi Họng",
        "Lấy ráy tai",
        "Lấy ráy tai cứng, ráy tai gây ù tai hoặc nghe kém.",
        15,
        200_000,
    ),
    ServiceSeed(
        "Răng Hàm Mặt",
        "Khám răng tổng quát",
        "Kiểm tra răng, nướu, khớp cắn; tư vấn điều trị.",
        20,
        150_000,
    ),
    ServiceSeed(
        "Răng Hàm Mặt",
        "Cạo vôi răng",
        "Làm sạch vôi răng, mảng bám; đánh bóng răng.",
        30,
        300_000,
    ),
    ServiceSeed(
        "Răng Hàm Mặt",
        "Trám răng sâu",
        "Trám răng sâu mức độ nhẹ và vừa. Không gồm điều trị tủy.",
        45,
        400_000,
    ),
    ServiceSeed(
        "Mắt",
        "Khám mắt tổng quát",
        "Đo thị lực, khám đỏ mắt, khô mắt, mỏi mắt.",
        20,
        180_000,
    ),
    ServiceSeed(
        "Mắt",
        "Đo khúc xạ",
        "Đo cận, viễn, loạn thị; tư vấn độ kính.",
        20,
        180_000,
    ),
    ServiceSeed(
        "Mắt",
        "Khám khô mắt",
        "Khô mắt, cộm mắt, mỏi mắt khi dùng máy tính lâu.",
        20,
        220_000,
    ),
]


@dataclass(frozen=True)
class DoctorSeed:
    email: str
    title: str
    name: str
    gender: Gender
    specialty: str
    years: int
    services: tuple[str, ...] | None = None  # None = mọi dịch vụ đang hoạt động của chuyên khoa
    is_active: bool = True


M, F = Gender.MALE, Gender.FEMALE
DOCTORS: list[DoctorSeed] = [
    DoctorSeed(
        "minh.tran@demo.local",
        "ThS. BS.",
        "Trần Minh",
        M,
        "Da liễu",
        10,
        ("Khám da liễu tổng quát", "Khám viêm da cơ địa"),
    ),
    DoctorSeed(
        "ha.nguyen@demo.local",
        "BS.CKI",
        "Nguyễn Thu Hà",
        F,
        "Da liễu",
        12,
        ("Khám da liễu tổng quát", "Tư vấn trị mụn", "Khám viêm da cơ địa", "Laser trị nám"),
    ),
    DoctorSeed(
        "bao.le@demo.local",
        "BS.",
        "Lê Quốc Bảo",
        M,
        "Da liễu",
        4,
        ("Khám da liễu tổng quát", "Tư vấn trị mụn"),
    ),
    DoctorSeed("nam.pham@demo.local", "BS.", "Phạm Hoàng Nam", M, "Nội tổng quát", 8),
    DoctorSeed("mai.hoang@demo.local", "BS.CKII", "Hoàng Thị Mai", F, "Nội tổng quát", 20),
    DoctorSeed("tung.ngo@demo.local", "ThS. BS.", "Ngô Văn Tùng", M, "Nội tổng quát", 11),
    DoctorSeed("huong.bui@demo.local", "BS.", "Bùi Thanh Hương", F, "Nội tổng quát", 6),
    DoctorSeed("anh.dang@demo.local", "BS.", "Đặng Mai Anh", F, "Nhi", 7),
    DoctorSeed("trang.trinh@demo.local", "BS.CKI", "Trịnh Thu Trang", F, "Nhi", 13),
    DoctorSeed("huy.ly@demo.local", "ThS. BS.", "Lý Gia Huy", M, "Nhi", 9),
    DoctorSeed("diep.phan@demo.local", "BS.", "Phan Ngọc Diệp", F, "Nhi", 5),
    DoctorSeed("long.vo@demo.local", "BS.CKI", "Võ Thành Long", M, "Tai Mũi Họng", 14),
    DoctorSeed("hanh.dinh@demo.local", "BS.", "Đinh Thị Hạnh", F, "Tai Mũi Họng", 6),
    DoctorSeed("phuc.mai@demo.local", "ThS. BS.", "Mai Xuân Phúc", M, "Tai Mũi Họng", 10),
    DoctorSeed("khoa.cao@demo.local", "BS.", "Cao Minh Khoa", M, "Răng Hàm Mặt", 7),
    DoctorSeed("uyen.ta@demo.local", "BS.CKI", "Tạ Thu Uyên", F, "Răng Hàm Mặt", 12),
    DoctorSeed("ducanh.ha@demo.local", "BS.", "Hà Đức Anh", M, "Răng Hàm Mặt", 4),
    DoctorSeed("thinh.vu@demo.local", "BS.", "Vũ Đức Thịnh", M, "Mắt", 9),
    DoctorSeed(
        "linh.doan@demo.local", "BS.", "Đoàn Khánh Linh", F, "Mắt", 3, is_active=False
    ),  # tài khoản đã khóa, để demo màn quản trị
    DoctorSeed("ngoc.lam@demo.local", "BS.CKI", "Lâm Bảo Ngọc", F, "Mắt", 15),
]

ADMINS: list[tuple[str, str]] = [
    ("admin@demo.local", "Trần Thị Hà"),
    ("admin2@demo.local", "Phạm Quốc Việt"),
]

DEMO_PATIENT = ("lan@demo.local", "Nguyễn Thị Lan", "0912345678", date(1994, 3, 12), F)
PATIENT_COUNT = 50
FAMILY_NAMES = ["Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Vũ", "Võ", "Đặng", "Bùi", "Đỗ", "Ngô"]
MIDDLE_NAMES = {M: ["Văn", "Đức", "Minh", "Quốc", "Hữu"], F: ["Thị", "Ngọc", "Thu", "Thanh", "Mai"]}
GIVEN_NAMES = {
    M: ["Hùng", "Dũng", "Tuấn", "Khang", "Phong", "Quân", "Sơn", "Thắng", "Long", "Hải"],
    F: ["Lan", "Hoa", "Hương", "Linh", "Trang", "Thảo", "Yến", "Nhung", "Vy", "Hằng"],
}

APPOINTMENT_PATIENTS = 45  # số bệnh nhân mẫu có lịch sắp tới
PAST_DAYS = 42  # lịch đã qua mô phỏng trong 6 tuần trước (đủ lịch sử cho điểm nguy cơ, P3)
PAST_PATIENTS = 50  # số bệnh nhân mẫu có lịch đã qua (Đã khám, Vắng mặt, Đã hủy)
# P3: mỗi bệnh nhân giả một "thói quen" (tỷ lệ vắng mặt, tỷ lệ xác nhận tham dự) để lịch sử có quy
# luật cho điểm nguy cơ vắng mặt; dữ liệu vẫn là giả lập (PRD mục 10).
PATIENT_HABITS = (
    (0.7, 0.04, 0.75),
    (0.2, 0.15, 0.5),
    (0.1, 0.45, 0.2),
)  # (tỷ trọng, vắng, xác nhận)
DEMO_DOCTOR = "minh.tran@demo.local"  # bác sĩ của kịch bản demo danh sách chờ, check-in
DEMO_SERVICE = "Khám da liễu tổng quát"
CHECKIN_DEMO_PATIENTS = ("benhnhan01@demo.local", "benhnhan02@demo.local", "benhnhan03@demo.local")
CANCEL_REASONS: list[str | None] = [
    "Bận việc đột xuất",
    "Đã khỏi, không cần khám",
    "Đặt nhầm giờ",
    None,
]
REVIEW_SHARE = 0.6  # khoảng 60% lịch Đã khám có đánh giá
REVIEW_RATINGS = [5, 5, 5, 5, 5, 4, 4, 4, 3, 2]  # lệch về hài lòng như đánh giá thật
REVIEW_COMMENTS: list[str | None] = [
    "Bác sĩ giải thích rõ ràng, dễ hiểu.",
    "Khám đúng giờ, không phải chờ lâu.",
    "Bác sĩ nhẹ nhàng, tư vấn kỹ.",
    "Phòng khám sạch sẽ, nhân viên thân thiện.",
    "Phải chờ hơn 20 phút so với giờ hẹn.",
    None,
    None,
    None,
]
REASONS: list[str | None] = [
    "Nổi mẩn đỏ ở tay",
    "Ho và sổ mũi 3 ngày",
    "Khám định kỳ",
    "Đau họng khi nuốt",
    "Mỏi mắt khi làm việc với máy tính",
    "Đau răng hàm dưới",
    None,
    None,
]

MORNING = (time(8, 0), time(11, 30))
AFTERNOON = (time(13, 30), time(17, 0))


async def seed_database(
    session: AsyncSession, clock: Clock, password: str = DEMO_PASSWORD
) -> dict[str, int]:
    """Nạp dữ liệu mẫu vào database trống. Đã có dữ liệu thì từ chối, không ghi đè."""
    async with session.begin():
        existing = (await session.execute(select(func.count()).select_from(User))).scalar_one()
        if existing:
            raise RuntimeError("Database đã có dữ liệu; seed chỉ chạy trên database trống.")

        now = clock.now()
        today = to_local(now).date()
        rng = random.Random(RANDOM_SEED)
        password_hash = await hash_password_async(password)

        specialties = {name: Specialty(name=name, description=desc) for name, desc in SPECIALTIES}
        session.add_all(specialties.values())
        await session.flush()

        services: dict[str, Service] = {}
        for item in SERVICES:
            services[item.name] = Service(
                specialty_id=specialties[item.specialty].id,
                name=item.name,
                scope_description=item.scope,
                duration_min=item.duration_min,
                ref_price_vnd=item.price_vnd,
                is_active=item.is_active,
            )
        session.add_all(services.values())

        admins = [
            User(email=email, password_hash=password_hash, role=UserRole.ADMIN, full_name=name)
            for email, name in ADMINS
        ]
        session.add_all(admins)
        await session.flush()

        doctor_ids = await _seed_doctors(session, specialties, services, password_hash, rng)
        shift_count = _seed_shifts(session, doctor_ids, today)
        time_off_count = _seed_time_offs(session, doctor_ids, today, created_by=admins[0].id)
        patient_count = await _seed_patients(session, password_hash, rng, now)

    appointment_count = await seed_appointments(session, clock)
    review_count = await seed_reviews(session, clock)
    extension = await seed_extension(session, clock)
    today_codes = await seed_demo_today(session, clock)
    return {
        "chuyên khoa": len(specialties),
        "dịch vụ": len(services),
        "bác sĩ": len(doctor_ids),
        "ca làm": shift_count,
        "ngày nghỉ": time_off_count,
        "bệnh nhân": patient_count,
        "quản trị": len(admins),
        "lịch hẹn": appointment_count,
        "đánh giá": review_count,
        "lịch lấp kín sáng thứ Bảy (demo danh sách chờ)": extension,
        "lịch hôm nay (demo check-in)": len(today_codes),
    }


async def seed_appointments(session: AsyncSession, clock: Clock) -> int:
    """Lịch hẹn mẫu, đặt và xử lý qua chính AppointmentService như người dùng thật.

    - Lịch đã qua trong 6 tuần trước: đặt "lúc đó" bằng đồng hồ tua lùi, rồi đi hết vòng đời
      (Đã khám, Vắng mặt, Đã hủy) nên lịch sử thay đổi có mốc thời gian hợp lý.
    - Lịch sắp tới trong 2 tuần tới; một phần được bệnh nhân đổi giờ hoặc hủy.

    Chạy được riêng trên database đã có danh mục, bác sĩ, bệnh nhân mẫu nhưng chưa có lịch hẹn
    (lệnh `seed-appointments`). Không tạo email: địa chỉ @demo.local không có thật.
    """
    async with session.begin():
        if (await session.execute(select(func.count()).select_from(Appointment))).scalar_one():
            raise RuntimeError("Database đã có lịch hẹn; bỏ qua lịch hẹn mẫu.")
        patients = list(
            (
                await session.execute(
                    select(User.id)
                    .where(User.role == UserRole.PATIENT, User.email.like("%@demo.local"))
                    .order_by(User.id)
                )
            ).scalars()
        )
        services = list(
            (
                await session.execute(
                    select(Service.id).where(Service.is_active.is_(True)).order_by(Service.id)
                )
            ).scalars()
        )

    rng = random.Random(RANDOM_SEED + 1)
    seeder = _AppointmentSeeder(session, clock, services, rng)
    past = await seeder.past(patients[:PAST_PATIENTS])
    upcoming = await seeder.upcoming(patients[:APPOINTMENT_PATIENTS])
    created = past + upcoming
    async with session.begin():
        await session.execute(delete(Notification).where(Notification.appointment_id.in_(created)))
    return len(created)


async def seed_reviews(session: AsyncSession, clock: Clock) -> int:
    """Đánh giá mẫu cho lịch Đã khám của bệnh nhân mẫu, gửi qua chính ReportService (FR-RPT-02).

    Mỗi đánh giá gửi 1–48 giờ sau buổi khám; mốc đó chưa tới thì bỏ qua. Tài khoản demo không có
    đánh giá sẵn để còn demo hộp thoại đánh giá. Chạy được riêng trên database đã có lịch hẹn mẫu
    (lệnh `seed-reviews`).
    """
    from app.modules.reports.schemas import ReviewCreate
    from app.modules.reports.service import ReportService

    async with session.begin():
        if (await session.execute(select(func.count()).select_from(Review))).scalar_one():
            raise RuntimeError("Database đã có đánh giá; bỏ qua đánh giá mẫu.")
        rows = (
            await session.execute(
                select(Appointment.id, Appointment.patient_id, Appointment.end_at)
                .join(User, User.id == Appointment.patient_id)
                .where(
                    Appointment.status == AppointmentStatus.COMPLETED,
                    User.email.like("%@demo.local"),
                    User.email != DEMO_PATIENT[0],
                )
                .order_by(Appointment.end_at, Appointment.id)
            )
        ).all()

    now = clock.now()
    rng = random.Random(RANDOM_SEED + 2)
    seed_clock = _SeedClock(now)
    reports = ReportService(session, seed_clock, get_settings())
    created = 0
    for appointment_id, patient_id, end_at in rows:
        if rng.random() >= REVIEW_SHARE:
            continue
        seed_clock.at = end_at + timedelta(hours=rng.randint(1, 48))
        if seed_clock.at > now:
            continue
        review = ReviewCreate(
            rating=rng.choice(REVIEW_RATINGS), comment=rng.choice(REVIEW_COMMENTS)
        )
        await reports.create_review(
            Actor(patient_id, UserRole.PATIENT, Channel.WEB), appointment_id, review
        )
        created += 1
    return created


def patient_habit(patient_id: int) -> tuple[float, float]:
    """(tỷ lệ vắng mặt, tỷ lệ xác nhận tham dự) cố định theo bệnh nhân, chọn theo PATIENT_HABITS."""
    roll = random.Random(RANDOM_SEED * 31 + patient_id).random()
    for share, no_show, confirm in PATIENT_HABITS:
        if roll < share:
            return no_show, confirm
        roll -= share
    return PATIENT_HABITS[-1][1], PATIENT_HABITS[-1][2]


async def _demo_ids(session: AsyncSession) -> tuple[int, int] | None:
    """(bác sĩ, dịch vụ) của kịch bản demo; database seed cũ không có thì None."""
    row = (
        await session.execute(
            select(User.id, Service.id)
            .join(DoctorService, DoctorService.doctor_id == User.id)
            .join(Service, Service.id == DoctorService.service_id)
            .where(User.email == DEMO_DOCTOR, Service.name == DEMO_SERVICE)
        )
    ).one_or_none()
    return (row[0], row[1]) if row else None


async def _patients_by_email(session: AsyncSession, emails: list[str]) -> list[int]:
    rows = (await session.execute(select(User.id, User.email).where(User.email.in_(emails)))).all()
    by_email = {email: user_id for user_id, email in rows}
    return [by_email[e] for e in emails if e in by_email]


async def seed_extension(session: AsyncSession, clock: Clock) -> int:
    """Dữ liệu mẫu cho demo danh sách chờ (P3, UC21): lấp kín sáng thứ Bảy gần nhất (cách hôm nay
    ít nhất 2 ngày) của BS. Trần Minh với dịch vụ khám da liễu tổng quát, bằng các bệnh nhân mẫu
    khác tài khoản demo. Đặt qua AppointmentService như người dùng thật; trả số lịch đã đặt.

    Chạy được riêng trên database đã nạp seed (lệnh `seed-extension`)."""
    from app.modules.appointments.schemas import BookRequest
    from app.modules.appointments.service import AppointmentService
    from app.modules.scheduling.service import AvailabilityQuery, SchedulingService

    settings = get_settings()
    now = clock.now()
    today = to_local(now).date()
    saturday = today + timedelta(days=(6 - today.isoweekday()) % 7)
    if saturday - today < timedelta(days=2):
        saturday += timedelta(days=7)
    async with session.begin():
        ids = await _demo_ids(session)
        patients = list(
            (
                await session.execute(
                    select(User.id)
                    .where(
                        User.role == UserRole.PATIENT,
                        User.email.like("%@demo.local"),
                        User.email != DEMO_PATIENT[0],
                    )
                    .order_by(User.id)
                )
            ).scalars()
        )
    if ids is None:
        return 0
    doctor_id, service_id = ids
    scheduling = SchedulingService(session, clock, settings)
    appointments = AppointmentService(session, clock, settings)
    rng = random.Random(RANDOM_SEED + 3)
    rng.shuffle(patients)
    created: list[int] = []
    result = await scheduling.availability(
        AvailabilityQuery(
            service_id, doctor_id, date_from=saturday, time_from=MORNING[0], time_to=time(12)
        )
    )
    for slot in result.days[0].slots:
        for patient_id in list(patients):
            try:
                booked = await appointments.book(
                    Actor(patient_id, UserRole.PATIENT, Channel.WEB),
                    BookRequest(service_id=service_id, doctor_id=doctor_id, start_at=slot.start_at),
                )
            except AppError:  # đủ 3 lịch hoặc trùng giờ: thử người khác
                patients.remove(patient_id)
                continue
            created.append(booked.id)
            patients.remove(patient_id)
            break
    if created:
        async with session.begin():
            await session.execute(
                delete(Notification).where(Notification.appointment_id.in_(created))
            )
    return len(created)


async def seed_demo_today(session: AsyncSession, clock: Clock) -> list[tuple[str, str]]:
    """Lịch hôm nay cho demo check-in (P3, UC22): ba bệnh nhân mẫu (ưu tiên benhnhan01–03, ai đã
    đủ 3 lịch thì lấy người kế tiếp) ở các khung trống kế tiếp của BS. Trần Minh, bắt đầu sau 15
    phút nữa. Hôm nay nghỉ hoặc hết khung thì không đặt gì. Trả (mã lịch, email bệnh nhân); chạy
    lại trước buổi demo bằng lệnh `seed-demo-today`."""
    from app.modules.appointments.schemas import BookRequest
    from app.modules.appointments.service import AppointmentService
    from app.modules.scheduling.service import AvailabilityQuery, SchedulingService

    settings = get_settings()
    now = clock.now()
    today = to_local(now).date()
    async with session.begin():
        ids = await _demo_ids(session)
        rows = (
            await session.execute(
                select(User.id, User.email)
                .where(
                    User.role == UserRole.PATIENT,
                    User.email.like("%@demo.local"),
                    User.email != DEMO_PATIENT[0],
                    User.is_active.is_(True),
                )
                .order_by(User.id)
            )
        ).all()
    if ids is None:
        return []
    preferred = {email: index for index, email in enumerate(CHECKIN_DEMO_PATIENTS)}
    candidates = sorted(rows, key=lambda row: (preferred.get(row[1], len(preferred)), row[0]))
    doctor_id, service_id = ids
    result = await SchedulingService(session, clock, settings).availability(
        AvailabilityQuery(service_id, doctor_id, date_from=today)
    )
    slots = [s for s in result.days[0].slots if s.start_at >= now + timedelta(minutes=15)]
    appointments = AppointmentService(session, clock, settings)
    booked: list[tuple[str, str]] = []
    created: list[int] = []
    for patient_id, email in candidates:
        if len(booked) == len(CHECKIN_DEMO_PATIENTS) or not slots:
            break
        slot = slots[0]
        try:
            appointment = await appointments.book(
                Actor(patient_id, UserRole.PATIENT, Channel.WEB),
                BookRequest(service_id=service_id, doctor_id=doctor_id, start_at=slot.start_at),
            )
        except AppError as err:
            if err.code == "SLOT_TAKEN":  # khung vừa bị đặt: bỏ khung, người này thử lại sau
                slots.pop(0)
            continue  # đủ 3 lịch hoặc trùng giờ: sang người kế tiếp
        slots.pop(0)
        booked.append((appointment.code, email))
        created.append(appointment.id)
    if created:
        async with session.begin():
            await session.execute(
                delete(Notification).where(Notification.appointment_id.in_(created))
            )
    return booked


@dataclass
class _SeedClock:
    """Đồng hồ tua được của seed: service đọc giờ qua đây nên lịch đã qua có mốc thời gian thật."""

    at: datetime

    def now(self) -> datetime:
        return self.at


def _weekday(day: date, *, step: int) -> date:
    """Phòng khám nghỉ Chủ nhật: dời sang ngày liền kề theo hướng `step`."""
    return day + timedelta(days=step) if day.isoweekday() == 7 else day


@dataclass(frozen=True)
class _Event:
    """Một việc trên dòng thời gian của seed: đặt lịch, hoặc cập nhật một lịch đã đặt."""

    at: datetime
    action: str  # book, cancel, arrive, complete, no_show
    patient_id: int
    appointment: "AppointmentOut | None" = None
    day: date | None = None


class _AppointmentSeeder:
    def __init__(
        self, session: AsyncSession, clock: Clock, services: list[int], rng: random.Random
    ) -> None:
        from app.modules.appointments.service import AppointmentService
        from app.modules.scheduling.service import SchedulingService

        settings = get_settings()
        self._now = clock.now()
        self._clock = _SeedClock(self._now)
        self._scheduling = SchedulingService(session, self._clock, settings)
        self._appointments = AppointmentService(session, self._clock, settings)
        self._services = services
        self._rng = rng

    async def past(self, patients: list[int]) -> list[int]:
        """Mô phỏng 6 tuần trước theo dòng thời gian: mỗi việc (đặt, đến, khám xong, vắng mặt,
        hủy) chạy đúng thứ tự với đồng hồ tua tới lúc đó, nên giới hạn 3 lịch, khung trống, hạn
        hủy 2 giờ đều được kiểm như thật; khung bị hủy trả lại cho người đặt sau."""
        today = to_local(self._now).date()
        queue: list[tuple[datetime, int, _Event]] = []
        order = itertools.count()  # cùng thời điểm thì việc nào lên lịch trước chạy trước

        def schedule(event: _Event) -> None:
            heapq.heappush(queue, (event.at, next(order), event))

        created: list[int] = []
        for index, patient_id in enumerate(patients):
            # tài khoản demo (bệnh nhân đầu tiên) luôn có đủ lịch sử để demo
            for _ in range(4 if index == 0 else self._rng.choice([3, 4, 5, 6, 7])):
                day = _weekday(today - timedelta(days=self._rng.randint(1, PAST_DAYS)), step=-1)
                # đặt trước 1–12 ngày, trong khoảng 07:00–21:00
                booked_at = local_datetime(
                    day - timedelta(days=self._rng.randint(1, 12)), time(7)
                ) + timedelta(minutes=self._rng.randint(0, 14 * 60))
                schedule(_Event(booked_at, "book", patient_id, day=day))

        while queue:
            at, _, event = heapq.heappop(queue)
            self._clock.at = at
            if event.action == "book" and event.day is not None:
                appointment = await self._book(event.patient_id, event.day)
                if appointment is not None:
                    created.append(appointment.id)
                    for follow in self._outcome(appointment, event.patient_id, booked_at=at):
                        schedule(follow)
            elif event.appointment is not None:
                follow_up = await self._apply(event)
                if follow_up is not None:
                    schedule(follow_up)
        return created

    def _outcome(
        self, appointment: "AppointmentOut", patient_id: int, *, booked_at: datetime
    ) -> "list[_Event]":
        """Kết quả buổi khám: khoảng 20% bệnh nhân hủy trước; còn lại vắng mặt hay đến khám theo
        thói quen của bệnh nhân (P3), người đã bấm "Tôi sẽ đến" ít vắng hơn hẳn."""
        roll = self._rng.random()
        cancel_at = appointment.start_at - timedelta(hours=self._rng.randint(3, 36))
        if roll < 0.2 and cancel_at > booked_at:
            return [_Event(cancel_at, "cancel", patient_id, appointment=appointment)]
        no_show_rate, confirm_rate = patient_habit(patient_id)
        events: list[_Event] = []
        confirm_at = appointment.start_at - timedelta(minutes=self._rng.randint(120, 24 * 60))
        confirmed = confirm_at > booked_at and self._rng.random() < confirm_rate
        if confirmed:
            events.append(_Event(confirm_at, "confirm", patient_id, appointment))
        lead_days = (appointment.start_at - booked_at).total_seconds() / 86_400
        # đặt càng sớm càng dễ quên (giả lập): 1 ngày ×0,7 … 12 ngày ×1,8
        lead_factor = 0.6 + 0.1 * min(lead_days, 12)
        if self._rng.random() < no_show_rate * (0.4 if confirmed else 1.4) * lead_factor:
            events.append(
                _Event(
                    appointment.start_at + timedelta(minutes=20), "no_show", patient_id, appointment
                )
            )
        else:
            events.append(
                _Event(
                    appointment.start_at - timedelta(minutes=10), "arrive", patient_id, appointment
                )
            )
        return events

    async def _apply(self, event: "_Event") -> "_Event | None":
        """Thực hiện một việc của bác sĩ hoặc bệnh nhân; trả việc kế tiếp nếu có."""
        from app.modules.appointments.schemas import StatusChangeRequest

        appointment = event.appointment
        assert appointment is not None
        if event.action == "cancel":
            await self._cancel(event.patient_id, appointment.id)
            return None
        if event.action == "confirm":
            await self._confirm(event.patient_id, appointment.id)
            return None
        doctor = Actor(appointment.doctor.id, UserRole.DOCTOR, Channel.WEB)
        status = {
            "no_show": AppointmentStatus.NO_SHOW,
            "arrive": AppointmentStatus.ARRIVED,
            "complete": AppointmentStatus.COMPLETED,
        }[event.action]
        await self._appointments.change_status(
            doctor, appointment.id, StatusChangeRequest(status=status)
        )
        if event.action == "arrive":
            return _Event(appointment.end_at, "complete", event.patient_id, appointment)
        return None

    async def upcoming(self, patients: list[int]) -> list[int]:
        self._clock.at = self._now
        today = to_local(self._now).date()
        created: list[int] = []
        for index, patient_id in enumerate(patients):
            wanted = 2 if index == 0 else self._rng.choice([1, 2, 2, 3])
            booked = 0
            # tài khoản demo thử lại tới khi đủ 2 lịch; người khác bỏ qua lượt không đặt được
            for _ in range(wanted * 3 if index == 0 else wanted):
                if booked == wanted:
                    break
                day = _weekday(today + timedelta(days=self._rng.randint(1, 13)), step=1)
                appointment = await self._book(patient_id, day)
                if appointment is None:
                    continue
                booked += 1
                created.append(appointment.id)
                roll = self._rng.random()
                if index == 0:  # lịch của tài khoản demo giữ nguyên để demo đổi, hủy
                    continue
                if roll < 0.15:
                    await self._reschedule(patient_id, appointment)
                elif roll < 0.25:
                    await self._cancel(patient_id, appointment.id)
                elif self._rng.random() < patient_habit(patient_id)[1] * 0.5:
                    await self._confirm(patient_id, appointment.id)  # xác nhận sớm trong app
        return created

    async def _book(self, patient_id: int, day: date) -> "AppointmentOut | None":
        from app.modules.appointments.schemas import BookRequest
        from app.modules.scheduling.service import AvailabilityQuery

        service_id = self._rng.choice(self._services)
        result = await self._scheduling.availability(AvailabilityQuery(service_id, date_from=day))
        slots = result.days[0].slots
        if not slots:
            return None
        slot = self._rng.choice(slots)
        channel = Channel.AGENT if self._rng.random() < 0.3 else Channel.WEB
        request = BookRequest(
            service_id=service_id,
            doctor_id=slot.doctors[0].id,
            start_at=slot.start_at,
            reason=self._rng.choice(REASONS),
        )
        try:
            return await self._appointments.book(
                Actor(patient_id, UserRole.PATIENT, channel), request
            )
        except AppError:  # trùng giờ với lịch khác của chính bệnh nhân, đủ 3 lịch: bỏ qua
            return None

    async def _reschedule(self, patient_id: int, appointment: "AppointmentOut") -> None:
        """Dời sang ngày khác của cùng bác sĩ, trong vài ngày sau lịch cũ."""
        from app.modules.appointments.schemas import RescheduleRequest
        from app.modules.scheduling.service import AvailabilityQuery

        day = appointment.start_at.date() + timedelta(days=self._rng.randint(1, 5))
        result = await self._scheduling.availability(
            AvailabilityQuery(appointment.service.id, appointment.doctor.id, date_from=day)
        )
        slots = result.days[0].slots
        if not slots:
            return
        request = RescheduleRequest(
            start_at=self._rng.choice(slots).start_at, doctor_id=appointment.doctor.id
        )
        with contextlib.suppress(AppError):  # trùng lịch khác của chính bệnh nhân: giữ lịch cũ
            await self._appointments.reschedule(
                Actor(patient_id, UserRole.PATIENT, Channel.WEB), appointment.id, request
            )

    async def _confirm(self, patient_id: int, appointment_id: int) -> None:
        """Bệnh nhân bấm "Tôi sẽ đến" (P3, UC23); lịch vừa bị hủy thì bỏ qua."""
        with contextlib.suppress(AppError):
            await self._appointments.confirm_attendance(
                Actor(patient_id, UserRole.PATIENT, Channel.WEB), appointment_id
            )

    async def _cancel(self, patient_id: int, appointment_id: int) -> None:
        from app.modules.appointments.schemas import CancelRequest

        request = CancelRequest(reason=self._rng.choice(CANCEL_REASONS))
        with contextlib.suppress(AppError):  # còn dưới 2 giờ: không hủy được trực tuyến
            await self._appointments.cancel(
                Actor(patient_id, UserRole.PATIENT, Channel.WEB), appointment_id, request
            )


async def _seed_doctors(
    session: AsyncSession,
    specialties: dict[str, Specialty],
    services: dict[str, Service],
    password_hash: str,
    rng: random.Random,
) -> list[int]:
    doctor_ids: list[int] = []
    for item in DOCTORS:
        user = User(
            email=item.email,
            password_hash=password_hash,
            role=UserRole.DOCTOR,
            full_name=f"{item.title} {item.name}",
            phone=_phone(rng),
            is_active=item.is_active,
        )
        session.add(user)
        await session.flush()
        bio = f"{item.years} năm kinh nghiệm khám và điều trị chuyên khoa {item.specialty.lower()}."
        session.add(
            Doctor(
                user_id=user.id,
                specialty_id=specialties[item.specialty].id,
                title=item.title,
                bio=bio,
                gender=item.gender,
            )
        )
        # Model không khai báo relationship nên phải ghi bác sĩ trước khi gán dịch vụ.
        await session.flush()
        names = item.services or tuple(
            s.name for s in SERVICES if s.specialty == item.specialty and s.is_active
        )
        session.add_all(
            DoctorService(doctor_id=user.id, service_id=services[name].id) for name in names
        )
        doctor_ids.append(user.id)
    await session.flush()
    return doctor_ids


def _seed_shifts(session: AsyncSession, doctor_ids: list[int], today: date) -> int:
    """Ca làm hiệu lực từ 7 tuần trước tới 6 tuần sau (docs mục 7.5).

    Bác sĩ chẵn: thứ Hai–Sáu cả ngày; bác sĩ lẻ: thứ Ba, thứ Năm chỉ buổi sáng. Ai cũng làm
    sáng thứ Bảy, giống giờ mở cửa trên trang chủ.
    """
    valid_from, valid_to = today - timedelta(days=PAST_DAYS + 7), today + timedelta(days=42)
    count = 0
    for index, doctor_id in enumerate(doctor_ids):
        for weekday in range(1, 7):
            blocks = [MORNING]
            if weekday <= 5 and (index % 2 == 0 or weekday in (1, 3, 5)):
                blocks.append(AFTERNOON)
            for start, end in blocks:
                session.add(
                    Shift(
                        doctor_id=doctor_id,
                        weekday=weekday,
                        start_time=start,
                        end_time=end,
                        valid_from=valid_from,
                        valid_to=valid_to,
                    )
                )
                count += 1
    return count


def _seed_time_offs(
    session: AsyncSession, doctor_ids: list[int], today: date, *, created_by: int
) -> int:
    """Vài ngày nghỉ: một ngày đã qua, phần còn lại trong 3 tuần tới (có cả nửa ngày)."""

    def next_weekday(weekday: int, weeks_ahead: int) -> date:
        days = (weekday - today.isoweekday()) % 7 or 7
        return today + timedelta(days=days + 7 * weeks_ahead)

    # (vị trí bác sĩ trong DOCTORS, ngày, từ giờ, đến giờ, lý do)
    plans: list[tuple[int, date, time, time, str]] = [
        (2, next_weekday(3, 0), time(0, 0), time(23, 59), "Nghỉ phép"),  # BS. Lê Quốc Bảo
        (0, next_weekday(5, 1), time(13, 0), time(17, 0), "Hội thảo chuyên môn"),
        (3, next_weekday(2, 0), time(8, 0), time(12, 0), "Công tác"),
        (7, next_weekday(4, 1), time(0, 0), time(23, 59), "Nghỉ phép"),
        (11, next_weekday(1, 2), time(0, 0), time(23, 59), "Nghỉ phép"),
        (14, next_weekday(6, 0), time(8, 0), time(12, 0), "Việc gia đình"),
        (17, next_weekday(3, 2), time(13, 0), time(17, 0), "Hội thảo chuyên môn"),
        (5, today - timedelta(days=5), time(0, 0), time(23, 59), "Nghỉ ốm"),
    ]
    for position, day, start, end, reason in plans:
        session.add(
            TimeOff(
                doctor_id=doctor_ids[position],
                start_at=local_datetime(day, start),
                end_at=local_datetime(day, end),
                reason=reason,
                created_by=created_by,
            )
        )
    return len(plans)


async def _seed_patients(
    session: AsyncSession, password_hash: str, rng: random.Random, now: datetime
) -> int:
    email, name, phone, birthday, gender = DEMO_PATIENT
    rows: list[tuple[str, str, str, date, Gender]] = [(email, name, phone, birthday, gender)]
    for number in range(1, PATIENT_COUNT):
        gender = rng.choice([M, F])
        full_name = " ".join(
            [
                rng.choice(FAMILY_NAMES),
                rng.choice(MIDDLE_NAMES[gender]),
                rng.choice(GIVEN_NAMES[gender]),
            ]
        )
        birthday = date(rng.randint(1950, 2018), rng.randint(1, 12), rng.randint(1, 28))
        rows.append((f"benhnhan{number:02d}@demo.local", full_name, _phone(rng), birthday, gender))

    for email, full_name, phone, birthday, gender in rows:
        user = User(
            email=email,
            password_hash=password_hash,
            role=UserRole.PATIENT,
            full_name=full_name,
            phone=phone,
            privacy_consent_at=now,
        )
        session.add(user)
        await session.flush()
        session.add(PatientProfile(user_id=user.id, date_of_birth=birthday, gender=gender))
    return len(rows)


def _phone(rng: random.Random) -> str:
    return rng.choice(["090", "091", "093", "097", "098"]) + f"{rng.randint(0, 9_999_999):07d}"
