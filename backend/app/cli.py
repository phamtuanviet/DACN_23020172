"""Lệnh quản trị. Chạy: python -m app.cli <lệnh> (xem: python -m app.cli --help)."""

import argparse
import asyncio
import getpass
import json
import sys
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from app.core.clock import SystemClock
from app.core.config import Environment, Settings, get_settings
from app.core.db import get_engine, get_sessionmaker
from app.core.errors import AppError
from app.db.enums import UserRole


def export_openapi(output: Path) -> None:
    """Xuất OpenAPI ra file để frontend sinh kiểu TypeScript (TD-17); không cần chạy server."""
    from app.main import create_app

    app = create_app(Settings(_env_file=None, app_env=Environment.DEVELOPMENT))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Đã ghi {output}")


def seed() -> None:
    settings = get_settings()
    if not settings.seed_allowed:
        sys.exit("Từ chối: không nạp dữ liệu giả ở production (docs mục 7.5).")
    from app.db.seed import DEMO_PASSWORD, seed_database

    # Staging công khai trên Internet: không dùng mật khẩu demo nằm trong repo.
    password = DEMO_PASSWORD if settings.is_development else _ask_password("tài khoản demo")

    async def run() -> dict[str, int]:
        try:
            async with get_sessionmaker()() as session:
                return await seed_database(session, SystemClock(), password)
        finally:
            await get_engine().dispose()

    try:
        counts = asyncio.run(run())
    except RuntimeError as exc:
        sys.exit(f"Bỏ qua: {exc}")
    print("Đã nạp dữ liệu mẫu: " + ", ".join(f"{n} {name}" for name, n in counts.items()))
    if settings.is_development:
        print(f"Tài khoản demo (@demo.local) dùng mật khẩu: {DEMO_PASSWORD}")
    else:
        print("Tài khoản demo (@demo.local) dùng mật khẩu vừa nhập.")


def seed_appointments() -> None:
    """Thêm lịch hẹn mẫu vào database đã nạp seed trước khi có AppointmentService."""
    settings = get_settings()
    if not settings.seed_allowed:
        sys.exit("Từ chối: không nạp dữ liệu giả ở production (docs mục 7.5).")
    from app.db.seed import seed_appointments as run_seed

    async def run() -> int:
        try:
            async with get_sessionmaker()() as session:
                return await run_seed(session, SystemClock())
        finally:
            await get_engine().dispose()

    try:
        count = asyncio.run(run())
    except RuntimeError as exc:
        sys.exit(f"Bỏ qua: {exc}")
    print(f"Đã thêm {count} lịch hẹn mẫu.")


def seed_reviews() -> None:
    """Thêm đánh giá mẫu vào database đã có lịch hẹn mẫu từ trước khi có module reports."""
    settings = get_settings()
    if not settings.seed_allowed:
        sys.exit("Từ chối: không nạp dữ liệu giả ở production (docs mục 7.5).")
    from app.db.seed import seed_reviews as run_seed

    async def run() -> int:
        try:
            async with get_sessionmaker()() as session:
                return await run_seed(session, SystemClock())
        finally:
            await get_engine().dispose()

    try:
        count = asyncio.run(run())
    except RuntimeError as exc:
        sys.exit(f"Bỏ qua: {exc}")
    print(f"Đã thêm {count} đánh giá mẫu.")


def seed_extension() -> None:
    """Dữ liệu mẫu cho phần mở rộng P3 trên database đã nạp seed: lấp kín một sáng thứ Bảy của
    bác sĩ demo (danh sách chờ) và đặt lịch hôm nay cho demo check-in."""
    settings = get_settings()
    if not settings.seed_allowed:
        sys.exit("Từ chối: không nạp dữ liệu giả ở production (docs mục 7.5).")
    from app.db.seed import seed_demo_today
    from app.db.seed import seed_extension as run_seed

    async def run() -> tuple[int, list[tuple[str, str]]]:
        try:
            async with get_sessionmaker()() as session:
                filled = await run_seed(session, SystemClock())
                codes = await seed_demo_today(session, SystemClock())
                return filled, codes
        finally:
            await get_engine().dispose()

    filled, codes = asyncio.run(run())
    print(f"Đã đặt {filled} lịch lấp kín sáng thứ Bảy của bác sĩ demo (demo danh sách chờ).")
    _print_today(codes)


def seed_demo_today() -> None:
    """Lịch hôm nay cho demo check-in (P3): chạy lại trước buổi demo."""
    settings = get_settings()
    if not settings.seed_allowed:
        sys.exit("Từ chối: không nạp dữ liệu giả ở production (docs mục 7.5).")
    from app.db.seed import seed_demo_today as run_seed

    async def run() -> list[tuple[str, str]]:
        try:
            async with get_sessionmaker()() as session:
                return await run_seed(session, SystemClock())
        finally:
            await get_engine().dispose()

    _print_today(asyncio.run(run()))


def _print_today(booked: list[tuple[str, str]]) -> None:
    if not booked:
        print("Hôm nay không còn khung trống của bác sĩ demo (hoặc là Chủ nhật): chưa đặt lịch.")
        return
    print("Lịch hôm nay để demo check-in (mã lịch, tài khoản bệnh nhân để mở mã QR):")
    for code, email in booked:
        print(f"  {code}  {email}")


def fit_no_show() -> None:
    """Ước trọng số điểm nguy cơ vắng mặt từ lịch đã biết kết quả (docs mục 5.10). Đo trước: ước
    trên 80% lịch, tính AUC trên 20% để riêng và so với trọng số đang dùng. Sau đó ước lại trên toàn
    bộ lịch (cách thường làm khi phương pháp đã được đo) và in dạng JSON để chép vào
    NO_SHOW_WEIGHTS. Chỉ đọc database."""
    from app.modules.appointments.risk import RiskInputs, auc, features, fit_weights, probability
    from app.modules.appointments.service import no_show_training_samples

    async def run() -> list[tuple[RiskInputs, bool]]:
        try:
            async with get_sessionmaker()() as session:
                return await no_show_training_samples(session)
        finally:
            await get_engine().dispose()

    samples = asyncio.run(run())
    if len(samples) < 20:
        sys.exit(f"Chỉ có {len(samples)} lịch đã biết kết quả: chưa đủ để ước trọng số.")
    holdout = samples[::5]
    weights = fit_weights([item for index, item in enumerate(samples) if index % 5])
    labels = [label for _, label in holdout]

    def holdout_auc(w: dict[str, float]) -> float | None:
        return auc([probability(features(inputs), w) for inputs, _ in holdout], labels)

    no_shows = sum(1 for _, label in samples if label)
    print(f"{len(samples)} lịch đã biết kết quả, {no_shows / len(samples):.1%} vắng mặt.")
    print(
        f"AUC trên {len(holdout)} lịch để riêng: ước trên {len(samples) - len(holdout)} lịch còn "
        f"lại {holdout_auc(weights)}, trọng số đang dùng "
        f"{holdout_auc(get_settings().no_show_weights)}."
    )
    print(f"Trọng số ước lại trên cả {len(samples)} lịch, để chép vào cấu hình:")
    print("NO_SHOW_WEIGHTS=" + json.dumps(fit_weights(samples)))


def _ask_password(purpose: str) -> str:
    """Nhập mật khẩu tương tác (không qua tham số dòng lệnh), kiểm tra theo FR-AUTH-01."""
    from app.modules.auth.schemas import Password

    try:
        password = TypeAdapter(Password).validate_python(getpass.getpass(f"Mật khẩu {purpose}: "))
    except ValidationError as exc:
        sys.exit(exc.errors()[0]["msg"])
    if getpass.getpass("Nhập lại mật khẩu: ") != password:
        sys.exit("Hai lần nhập mật khẩu không khớp.")
    return password


def create_admin(email: str) -> None:
    """Tạo quản trị đầu tiên; mật khẩu nhập tương tác, không qua tham số dòng lệnh (docs 7.5)."""
    from app.modules.auth.schemas import Email
    from app.modules.auth.service import create_user

    try:
        email = TypeAdapter(Email).validate_python(email)
    except ValidationError as exc:
        sys.exit(exc.errors()[0]["msg"])
    password = _ask_password("quản trị")
    full_name = input("Họ tên: ").strip() or "Quản trị"

    async def run() -> int:
        try:
            async with get_sessionmaker()() as session, session.begin():
                user = await create_user(
                    session,
                    email=email,
                    password=password,
                    role=UserRole.ADMIN,
                    full_name=full_name,
                )
                return user.id
        finally:
            await get_engine().dispose()

    try:
        user_id = asyncio.run(run())
    except AppError as exc:
        sys.exit(exc.message)
    print(f"Đã tạo quản trị {email} (id {user_id}).")


def import_catalog(file: Path) -> None:
    sys.exit(f"Chưa hiện thực: nhập danh mục từ {file}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("export-openapi", help="Xuất OpenAPI ra file").add_argument("output", type=Path)
    sub.add_parser("seed", help="Nạp dữ liệu giả (development, staging)")
    sub.add_parser("seed-appointments", help="Thêm lịch hẹn mẫu vào database đã có seed")
    sub.add_parser("seed-reviews", help="Thêm đánh giá mẫu vào database đã có lịch hẹn mẫu")
    sub.add_parser("seed-extension", help="Thêm dữ liệu demo phần mở rộng P3 vào database có seed")
    sub.add_parser("seed-demo-today", help="Đặt lịch hôm nay cho demo check-in (P3)")
    sub.add_parser("fit-no-show", help="Ước trọng số điểm nguy cơ vắng mặt (P3), chỉ đọc")
    sub.add_parser("create-admin", help="Tạo tài khoản quản trị đầu tiên").add_argument(
        "--email", required=True
    )
    sub.add_parser("import-catalog", help="Nhập danh mục từ YAML").add_argument("file", type=Path)

    args = parser.parse_args(argv)
    match args.command:
        case "export-openapi":
            export_openapi(args.output)
        case "seed":
            seed()
        case "seed-appointments":
            seed_appointments()
        case "seed-reviews":
            seed_reviews()
        case "seed-extension":
            seed_extension()
        case "seed-demo-today":
            seed_demo_today()
        case "fit-no-show":
            fit_no_show()
        case "create-admin":
            create_admin(args.email)
        case "import-catalog":
            import_catalog(args.file)


if __name__ == "__main__":
    main()
