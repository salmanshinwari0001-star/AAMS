"""Pydantic validation for Student form data."""
from datetime import date
from pydantic import BaseModel, ConfigDict, field_validator

class StudentInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")
    first_name: str
    father_name: str
    admission_date: date
    last_name: str | None = None
    grandfather_name: str | None = None
    date_of_birth: date | None = None
    gender: str | None = None
    phone: str | None = None
    email: str | None = None
    province: str | None = None
    district: str | None = None
    address: str | None = None
    notes: str | None = None

    @field_validator("first_name", "father_name")
    @classmethod
    def required_nonblank(cls, value):
        if not value or not value.strip():
            raise ValueError("This field is required.")
        return value.strip()

    @field_validator("gender")
    @classmethod
    def valid_gender(cls, value):
        if value in (None, ""):
            return None
        if value not in {"Male", "Female", "Other"}:
            raise ValueError("Choose Male, Female, or Other.")
        return value

    @field_validator("email")
    @classmethod
    def valid_email(cls, value):
        if value in (None, ""):
            return None
        if value.count("@") != 1 or "." not in value.rsplit("@", 1)[-1]:
            raise ValueError("Enter a valid email address.")
        return value

    @field_validator("date_of_birth")
    @classmethod
    def dob_not_future(cls, value):
        if value and value > date.today():
            raise ValueError("Date of birth cannot be in the future.")
        return value

    @field_validator("admission_date")
    @classmethod
    def admission_not_future(cls, value):
        if value > date.today():
            raise ValueError("Admission date cannot be in the future.")
        return value
