"""Untrusted AI output schema: fields may be missing, never inferred."""
import re
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")

class StudentVoiceExtraction(BaseModel):
    """Nullable draft fields; Student Code and IDs are deliberately forbidden."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    father_name: str | None = Field(default=None, max_length=100)
    grandfather_name: str | None = Field(default=None, max_length=100)
    date_of_birth: date | None = None
    gender: str | None = Field(default=None, max_length=20)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=254)
    province: str | None = Field(default=None, max_length=100)
    district: str | None = Field(default=None, max_length=100)
    address: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=4000)
    admission_date: date | None = None
    program_name: str | None = Field(default=None, max_length=100)
    guardian_name: str | None = Field(default=None, max_length=200)
    guardian_phone: str | None = Field(default=None, max_length=40)
    guardian_relationship: str | None = Field(default=None, max_length=60)
    confidence_score: float | None = Field(default=None, ge=0, le=1)

    @field_validator("gender")
    @classmethod
    def supported_gender(cls, value):
        if value in (None, ""):
            return None
        if value not in {"Male", "Female", "Other"}:
            raise ValueError("Gender must be Male, Female, or Other.")
        return value

    @field_validator("email")
    @classmethod
    def valid_email(cls, value):
        if value in (None, ""):
            return None
        if not _EMAIL_RE.fullmatch(value):
            raise ValueError("Invalid email address.")
        return value

    @field_validator("date_of_birth", "admission_date")
    @classmethod
    def no_future_dates(cls, value):
        if value and value > date.today():
            raise ValueError("Future dates are not accepted in an extraction draft.")
        return value
