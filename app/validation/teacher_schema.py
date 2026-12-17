"""Strict Pydantic validation for Teacher registration and profile forms."""
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel, ConfigDict, Field, field_validator

EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
GENDERS = {"Male", "Female", "Other"}
EMPLOYMENT_TYPES = {"FULL_TIME", "PART_TIME", "CONTRACT", "VOLUNTEER"}
SALARY_TYPES = {"COMMISSION", "FIXED", "HYBRID"}


class TeacherInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    first_name: str = Field(min_length=1, max_length=100)
    joining_date: date
    last_name: str | None = Field(default=None, max_length=100)
    father_name: str | None = Field(default=None, max_length=100)
    specialty: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=254)
    address: str | None = Field(default=None, max_length=1000)
    gender: str | None = Field(default=None, max_length=20)
    date_of_birth: date | None = None
    national_id: str | None = Field(default=None, max_length=40)
    province: str | None = Field(default=None, max_length=100)
    district: str | None = Field(default=None, max_length=100)
    education_level: str | None = Field(default=None, max_length=100)
    employment_type: str | None = Field(default=None, max_length=20)
    salary_type: str = Field(default="COMMISSION", max_length=20)
    emergency_contact_name: str | None = Field(default=None, max_length=120)
    emergency_contact_phone: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=4000)
    commission_percent: Decimal | None = None

    @field_validator("first_name")
    @classmethod
    def required_nonblank(cls, value):
        if not value or not value.strip():
            raise ValueError("First name is required.")
        return value.strip()

    @field_validator("email")
    @classmethod
    def valid_email(cls, value):
        if value in (None, ""):
            return None
        if not EMAIL_RE.fullmatch(value):
            raise ValueError("Enter a valid email address.")
        return value

    @field_validator("gender")
    @classmethod
    def valid_gender(cls, value):
        if value in (None, ""):
            return None
        if value not in GENDERS:
            raise ValueError("Choose Male, Female, or Other.")
        return value

    @field_validator("employment_type")
    @classmethod
    def valid_employment_type(cls, value):
        if value in (None, ""):
            return None
        if value not in EMPLOYMENT_TYPES:
            raise ValueError("Choose a valid employment type.")
        return value

    @field_validator("salary_type")
    @classmethod
    def valid_salary_type(cls, value):
        clean = (value or "COMMISSION").strip().upper()
        if clean not in SALARY_TYPES:
            raise ValueError("Choose COMMISSION, FIXED, or HYBRID salary type.")
        return clean

    @field_validator("date_of_birth")
    @classmethod
    def dob_not_future(cls, value):
        if value and value > date.today():
            raise ValueError("Date of birth cannot be in the future.")
        return value

    @field_validator("commission_percent")
    @classmethod
    def valid_commission(cls, value):
        if value is None:
            return None
        try:
            amount = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("Commission percent must be a number between 0 and 100.") from exc
        if not amount.is_finite() or amount < 0 or amount > 100:
            raise ValueError("Commission percent must be between 0 and 100.")
        scaled = amount * 100
        integral = scaled.quantize(Decimal(1))
        if scaled != integral:
            raise ValueError("Commission percent may have at most two decimal places.")
        return amount
