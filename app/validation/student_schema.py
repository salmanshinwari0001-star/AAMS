"""Strict Pydantic validation for Student form data."""
import re
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")

class StudentInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    first_name: str = Field(min_length=1, max_length=100)
    father_name: str = Field(min_length=1, max_length=100)
    admission_date: date
    last_name: str | None = Field(default=None, max_length=100)
    grandfather_name: str | None = Field(default=None, max_length=100)
    date_of_birth: date | None = None
    gender: str | None = Field(default=None, max_length=20)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=254)
    province: str | None = Field(default=None, max_length=100)
    district: str | None = Field(default=None, max_length=100)
    address: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=4000)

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
        if not EMAIL_RE.fullmatch(value):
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

    @model_validator(mode="after")
    def dates_are_consistent(self):
        if self.date_of_birth and self.date_of_birth > self.admission_date:
            raise ValueError("Date of birth cannot be after the admission date.")
        return self
