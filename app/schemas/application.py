from pydantic import BaseModel, ConfigDict, EmailStr
from typing import List, Optional, Dict
from datetime import datetime

class AddressItem(BaseModel):
    period_from: str = ""
    period_to: str = ""
    address: str = ""

class WorkItem(BaseModel):
    company: str = ""
    period: str = ""
    position: str = ""

class VisaItem(BaseModel):
    period: str = ""
    country: str = ""

class ApplicationCreate(BaseModel):
    fee_tier: str = "standard_160"
    full_name: str
    phone: str
    email: EmailStr
    birth_date: str
    birth_country: str
    birth_city: str
    birth_citizenship: str
    previous_citizenship: Optional[str] = None

    marital_status: str
    marital_status_date: Optional[str] = None

    departure_address: str
    addresses_10yr: List[AddressItem] = []

    education_name: Optional[str] = None
    education_year: Optional[str] = None
    education_specialty: Optional[str] = None
    diploma_uploaded: Optional[bool] = False

    work_experience: List[WorkItem] = []

    lost_citizenship: bool = False
    lost_citizenship_details: Optional[str] = None
    lithuania_acquaintances: Optional[str] = None
    had_visas_5yr: bool = False
    visas_5yr_details: Optional[List[VisaItem]] = []
    had_visa_refusals: bool = False
    visa_refusals_details: Optional[str] = None
    applied_for_asylum: bool = False
    asylum_country: Optional[str] = None

    declaration_purpose: str = "first_time"
    declaration_date: str = ""
    signature_data: str = ""
    visited_countries: Dict[str, str] = {}

    # Прикрепленные документы и фотографии
    passport_photo: Optional[str] = None
    license_front_photo: Optional[str] = None
    license_back_photo: Optional[str] = None
    police_clearance_photo: Optional[str] = None
    has_visa_or_residence: bool = False
    visa_or_residence_photo: Optional[str] = None
    visa_or_residence_back_photo: Optional[str] = None

class ApplicationListItem(BaseModel):
    """Lean row for dashboard lists (no heavy media TEXT columns)."""
    id: int
    tracking_number: Optional[str] = None
    created_at: Optional[datetime] = None
    status: Optional[str] = "NEW"
    full_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    fee_tier: Optional[str] = None
    birth_date: Optional[str] = None
    birth_citizenship: Optional[str] = None
    departure_address: Optional[str] = None
    user_id: Optional[int] = None
    cancelled_at: Optional[datetime] = None
    has_visa_or_residence: Optional[bool] = False
    residence_permit_pdf: Optional[str] = None
    residence_permit_message: Optional[str] = None
    residence_permit_issued_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class ApplicationListPage(BaseModel):
    items: List[ApplicationListItem]
    total: int
    limit: int
    offset: int
    has_more: bool


class ApplicationResponse(BaseModel):
    id: int
    tracking_number: Optional[str] = None
    created_at: Optional[datetime] = None
    status: Optional[str] = "NEW"
    full_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    fee_tier: Optional[str] = None
    birth_date: Optional[str] = None
    birth_citizenship: Optional[str] = None
    departure_address: Optional[str] = None
    user_id: Optional[int] = None
    cancelled_at: Optional[datetime] = None
    passport_photo: Optional[str] = None
    license_front_photo: Optional[str] = None
    license_back_photo: Optional[str] = None
    police_clearance_photo: Optional[str] = None
    has_visa_or_residence: Optional[bool] = False
    visa_or_residence_photo: Optional[str] = None
    visa_or_residence_back_photo: Optional[str] = None
    residence_permit_pdf: Optional[str] = None
    residence_permit_message: Optional[str] = None
    residence_permit_issued_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class IssuePermitRequest(BaseModel):
    pdf_base64: str
    message: Optional[str] = None

class ApplicationUpdate(BaseModel):
    fee_tier: Optional[str] = None
    status: Optional[str] = None
    full_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[EmailStr] = None
    birth_date: Optional[str] = None
    birth_country: Optional[str] = None
    birth_city: Optional[str] = None
    birth_citizenship: Optional[str] = None
    previous_citizenship: Optional[str] = None

    marital_status: Optional[str] = None
    marital_status_date: Optional[str] = None

    departure_address: Optional[str] = None
    addresses_10yr: Optional[List[AddressItem]] = None

    education_name: Optional[str] = None
    education_year: Optional[str] = None
    education_specialty: Optional[str] = None
    diploma_uploaded: Optional[bool] = None

    work_experience: Optional[List[WorkItem]] = None

    lost_citizenship: Optional[bool] = None
    lost_citizenship_details: Optional[str] = None
    lithuania_acquaintances: Optional[str] = None
    had_visas_5yr: Optional[bool] = None
    visas_5yr_details: Optional[List[VisaItem]] = None
    had_visa_refusals: Optional[bool] = None
    visa_refusals_details: Optional[str] = None
    applied_for_asylum: Optional[bool] = None
    asylum_country: Optional[str] = None

    declaration_purpose: Optional[str] = None
    declaration_date: Optional[str] = None
    signature_data: Optional[str] = None
    visited_countries: Optional[Dict[str, str]] = None

    # Прикрепленные документы и фотографии
    passport_photo: Optional[str] = None
    license_front_photo: Optional[str] = None
    license_back_photo: Optional[str] = None
    police_clearance_photo: Optional[str] = None
    has_visa_or_residence: Optional[bool] = None
    visa_or_residence_photo: Optional[str] = None
    visa_or_residence_back_photo: Optional[str] = None
