from datetime import datetime, timezone
from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from .base import Base


class Application(Base):
    """
    Модель анкеты / досье водителя на получение ВНЖ (MIGRIS).
    """
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    # Public case number for drivers/managers (e.g. PRT-A7K2M9)
    tracking_number: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True, index=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )
    status: Mapped[str | None] = mapped_column(String, default="NEW", index=True)  # NEW, IN_REVIEW, APPROVED, REJECTED, CANCELLED, PERMIT_ISSUED
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)

    # Связь с зарегистрированным пользователем (если авторизован)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)

    # 1. Пошлина
    fee_tier: Mapped[str | None] = mapped_column(String, nullable=True)  # standard_160 / urgent_320

    # 2. Личные и контактные данные
    full_name: Mapped[str | None] = mapped_column(String, nullable=True)
    phone: Mapped[str | None] = mapped_column(String, nullable=True)
    email: Mapped[str | None] = mapped_column(String, nullable=True)
    birth_date: Mapped[str | None] = mapped_column(String, nullable=True)
    birth_country: Mapped[str | None] = mapped_column(String, nullable=True)
    birth_city: Mapped[str | None] = mapped_column(String, nullable=True)
    birth_citizenship: Mapped[str | None] = mapped_column(String, nullable=True)
    previous_citizenship: Mapped[str | None] = mapped_column(String, nullable=True)

    # 3. Семейное положение
    marital_status: Mapped[str | None] = mapped_column(String, nullable=True)
    marital_status_date: Mapped[str | None] = mapped_column(String, nullable=True)

    # 4. Адреса
    departure_address: Mapped[str | None] = mapped_column(String, nullable=True)
    addresses_10yr: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON-список адресов за 10 лет

    # 5. Образование и файл диплома
    education_name: Mapped[str | None] = mapped_column(String, nullable=True)
    education_year: Mapped[str | None] = mapped_column(String, nullable=True)
    education_specialty: Mapped[str | None] = mapped_column(String, nullable=True)
    diploma_file_path: Mapped[str | None] = mapped_column(String, nullable=True)

    # 6. Опыт работы
    work_experience: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON-список

    # 7. Миграционные вопросы
    lost_citizenship: Mapped[bool | None] = mapped_column(Boolean, default=False)
    lost_citizenship_details: Mapped[str | None] = mapped_column(String, nullable=True)
    lithuania_acquaintances: Mapped[str | None] = mapped_column(String, nullable=True)
    had_visas_5yr: Mapped[bool | None] = mapped_column(Boolean, default=False)
    visas_5yr_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    had_visa_refusals: Mapped[bool | None] = mapped_column(Boolean, default=False)
    visa_refusals_details: Mapped[str | None] = mapped_column(String, nullable=True)
    applied_for_asylum: Mapped[bool | None] = mapped_column(Boolean, default=False)
    asylum_country: Mapped[str | None] = mapped_column(String, nullable=True)

    # 8. Декларация безопасности (48 стран) и подпись
    declaration_purpose: Mapped[str | None] = mapped_column(String, nullable=True)  # first_time / renewal
    declaration_date: Mapped[str | None] = mapped_column(String, nullable=True)
    signature_data: Mapped[str | None] = mapped_column(Text, nullable=True)  # Base64 подписи
    visited_countries: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON {country_id: period}

    # 9. Прикрепленные документы и фотографии
    passport_photo: Mapped[str | None] = mapped_column(Text, nullable=True)
    license_front_photo: Mapped[str | None] = mapped_column(Text, nullable=True)
    license_back_photo: Mapped[str | None] = mapped_column(Text, nullable=True)
    police_clearance_photo: Mapped[str | None] = mapped_column(Text, nullable=True)
    has_visa_or_residence: Mapped[bool | None] = mapped_column(Boolean, default=False)
    visa_or_residence_photo: Mapped[str | None] = mapped_column(Text, nullable=True)
    visa_or_residence_back_photo: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 10. Сгенерированные файлы PDF
    declaration_pdf_path: Mapped[str | None] = mapped_column(String, nullable=True)
    dossier_pdf_path: Mapped[str | None] = mapped_column(String, nullable=True)

    # 11. Issued residence permit (ВНЖ) from manager
    residence_permit_pdf: Mapped[str | None] = mapped_column(Text, nullable=True)
    residence_permit_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    residence_permit_issued_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
