"""Cấu hình theo môi trường (docs mục 4.5, 11.4).

Một image chạy cho cả ba môi trường; khác nhau chỉ ở biến môi trường và file secret:
- development: giá trị mặc định chạy được ngay với compose.yaml.
- staging:     giống production, nhưng được bật /docs và nạp dữ liệu giả.
- production:  tắt /docs, chặn seed, bắt buộc đủ secret thật khi khởi động.

Thứ tự ưu tiên: file trong /run/secrets (Docker secrets) → biến môi trường → .env → mặc định.
Tên file trùng tên trường, ví dụ /run/secrets/database_url. Development không có /run/secrets
nên chỉ dùng biến môi trường.
"""

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

SECRETS_DIR = Path("/run/secrets")
DEV_JWT_KEY = "dev:dev-only-insecure-signing-key-change-me"
# Trọng số mặc định của điểm nguy cơ vắng mặt (System Design mục 5.10), ước bằng
# `python -m app.cli fit-no-show` trên dữ liệu seed ngày 27/10/2026 (201 lịch đã biết kết quả, AUC
# 0,99 trên phần để riêng). Dữ liệu giả lập nên chỉ minh họa phương pháp; dữ liệu thật thì ước lại
# rồi ghi vào cấu hình NO_SHOW_WEIGHTS.
DEFAULT_NO_SHOW_WEIGHTS = {
    "intercept": -4.78,
    "prior_rate": 2.69,
    "lead_days": 0.38,
    "unconfirmed": 2.86,
    "first_visit": -0.02,
    "edge_slot": -0.4,
}


class Environment(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


class LlmProvider(StrEnum):
    DEEPSEEK = "deepseek"  # API tương thích OpenAI, chạy chế độ không suy luận (agent/llm.py)
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    FAKE = "fake"  # mô hình giả theo luật, chỉ cho development và e2e (không gọi mạng)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- Môi trường ---
    app_env: Environment = Environment.DEVELOPMENT
    release: str = "local"  # git SHA của bản phát hành, deploy.sh truyền vào
    public_base_url: str = "http://localhost:3000"

    # --- Database, Valkey ---
    database_url: SecretStr = SecretStr("postgresql+psycopg://dacn:dacn@localhost:5432/dacn")
    database_migrator_url: SecretStr | None = None  # role app_migrator, chỉ bước migrate dùng
    db_pool_size: int = 4
    db_max_overflow: int = 2
    valkey_url: SecretStr = SecretStr("redis://localhost:6379/0")

    # --- Xác thực (TD-07) ---
    jwt_keys: SecretStr = SecretStr(DEV_JWT_KEY)  # "kid:secret[,kid_cũ:secret_cũ]"
    access_token_ttl_min: int = 30
    refresh_token_ttl_days: int = 7

    # --- Quy tắc nghiệp vụ (PRD mục 7, các giá trị "đề xuất") ---
    clinic_tz: str = "Asia/Ho_Chi_Minh"
    clinic_name: str = "Phòng khám DACN"  # tên trong email, giống CLINIC.name của frontend
    clinic_address: str = ""
    clinic_phone: str = ""
    booking_window_days: int = 30
    change_deadline_hours: int = 2
    max_active_appointments: int = 3
    rating_min_count: int = 3  # dưới ngưỡng thì hồ sơ bác sĩ chưa hiện điểm (FR-RPT-03)
    proposal_ttl_min: int = 10
    agent_daily_message_limit: int = 50
    reminder_hours_before: int = 24
    chat_retention_days: int = 365

    # --- Phần mở rộng P3 (System Design mục 5.8–5.10) ---
    # Ký mã check-in và liên kết trong email (TD-36). Thiếu thì suy ra từ khóa JWT hiện tại, nên
    # deploy không hỏng khi chưa khai secret; xoay khóa thì liên kết đã gửi hết hiệu lực.
    link_signing_key: SecretStr | None = None
    waitlist_max_active: int = 3  # BR-12
    waitlist_max_range_days: int = 14  # FR-WL-01
    waitlist_hold_min: int = 15  # BR-12: thời gian giữ khung cho người được mời
    no_show_weights: dict[str, float] = Field(default_factory=lambda: dict(DEFAULT_NO_SHOW_WEIGHTS))
    no_show_thresholds: tuple[float, float] = (0.15, 0.35)  # Vừa từ 0,15; Cao từ 0,35
    events_max_streams: int = 3  # luồng SSE /events mỗi người dùng trên một tiến trình

    # --- LLM (TD-21, docs mục 6.8) ---
    llm_provider: LlmProvider = LlmProvider.DEEPSEEK
    llm_model: str = "deepseek-flash"  # DeepSeek-V4.1-Flash
    llm_fallback_model: str | None = None  # cùng nhà cung cấp, đã qua bộ kịch bản đánh giá
    llm_api_key: SecretStr | None = None
    llm_timeout_s: int = 30
    llm_daily_budget_usd: float = 5.0
    # Đơn giá để quy token ra tiền cho trần chi phí ngày (USD cho 1 triệu token); mặc định là giá
    # giờ cao điểm, không trúng cache của deepseek-flash (11/2026), nên trần không bị tính thiếu.
    # Đổi mô hình thì đổi theo bảng giá của nhà cung cấp (gpt-4o-mini: 0.15 và 0.60).
    llm_input_usd_per_mtok: float = 0.30
    llm_output_usd_per_mtok: float = 1.20

    # --- Email (TD-28) ---
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = False
    smtp_timeout_s: int = 15
    # Bỏ trống thì gửi từ chính smtp_user: Gmail SMTP bắt người gửi trùng tài khoản đăng nhập,
    # và địa chỉ đó chỉ nằm trong secret, không lộ trong deploy/env/*.env của repo công khai.
    mail_from: str | None = "no-reply@dacn.local"

    # --- Quan sát ---
    sentry_dsn: SecretStr | None = None
    log_level: str = "INFO"

    @field_validator(
        "database_migrator_url",
        "llm_fallback_model",
        "llm_api_key",
        "link_signing_key",
        "smtp_user",
        "smtp_password",
        "mail_from",
        "sentry_dsn",
        mode="before",
    )
    @classmethod
    def _blank_means_unset(cls, value: object) -> object:
        """File secret rỗng hoặc dòng `X=` trong env file được hiểu là chưa cấu hình."""
        return None if isinstance(value, str) and not value.strip() else value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """File secret thắng biến môi trường (mặc định của pydantic-settings là ngược lại).

        Nhờ vậy một dòng trùng tên trong deploy/env/*.env, kể cả dòng để trống,
        không thể đè lên secret thật ghi từ GitHub Environments.
        """
        return init_settings, file_secret_settings, env_settings, dotenv_settings

    # ---------------------------------------------------------------- suy ra từ môi trường
    @property
    def is_development(self) -> bool:
        return self.app_env is Environment.DEVELOPMENT

    @property
    def is_production(self) -> bool:
        return self.app_env is Environment.PRODUCTION

    @property
    def docs_enabled(self) -> bool:
        return not self.is_production

    @property
    def seed_allowed(self) -> bool:
        return not self.is_production

    @property
    def migration_database_url(self) -> str:
        url = self.database_migrator_url or self.database_url
        return url.get_secret_value()

    @property
    def sender_address(self) -> str:
        """Địa chỉ người gửi email: MAIL_FROM, bỏ trống thì dùng tài khoản SMTP."""
        return self.mail_from or self.smtp_user or "no-reply@dacn.local"

    def validate_for_runtime(self) -> None:
        """Gọi khi backend/worker khởi động. Staging và production từ chối chạy với cấu hình dev."""
        if self.is_development:
            return
        problems: list[str] = []
        # Secret thiếu trên GitHub thành file rỗng: báo ngay thay vì lỗi kết nối khó hiểu về sau.
        required = {
            "database_url": self.database_url,
            "valkey_url": self.valkey_url,
            "jwt_keys": self.jwt_keys,
        }
        problems += [
            f"thiếu {name}"
            for name, value in required.items()
            if not value.get_secret_value().strip()
        ]
        if self.jwt_keys.get_secret_value() == DEV_JWT_KEY:
            problems.append("jwt_keys đang là khóa dev")
        link_key = self.link_signing_key
        if link_key is not None and len(link_key.get_secret_value().encode()) < 24:
            problems.append("link_signing_key phải dài ít nhất 24 ký tự")
        if "localhost" in self.database_url.get_secret_value():
            problems.append("database_url trỏ tới localhost")
        if not self.public_base_url.startswith("https://"):
            problems.append("public_base_url phải dùng https")
        if not self.smtp_starttls:
            problems.append("smtp_starttls phải bật")
        if self.mail_from is None and self.smtp_user is None:
            problems.append("thiếu mail_from (hoặc smtp_user để gửi từ chính tài khoản SMTP)")
        if self.is_production and self.sentry_dsn is None:
            problems.append("thiếu sentry_dsn")
        if self.llm_provider is LlmProvider.FAKE:
            problems.append("llm_provider=fake chỉ dùng ở development")
        if problems:
            raise RuntimeError(f"Cấu hình {self.app_env} không hợp lệ: " + "; ".join(problems))


@lru_cache
def get_settings() -> Settings:
    if SECRETS_DIR.is_dir():
        return Settings(_secrets_dir=SECRETS_DIR)
    return Settings()
