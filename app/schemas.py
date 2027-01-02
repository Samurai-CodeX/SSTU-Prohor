"""Explicit API fields keep credentials and internal ORM state out of responses."""
from datetime import time
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, SecretStr

Id = Annotated[int, Field(gt=0, le=2**63 - 1)]
Name = Annotated[str, Field(min_length=1, max_length=150)]
Code = Annotated[str, Field(min_length=1, max_length=20)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Login(Input):
    identifier: str = Field(min_length=1, max_length=320)
    password: SecretStr = Field(min_length=1, max_length=4096)


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: str


class Account(BaseModel):
    id: int
    name: str
    teacher_code: str
    role: str
    teacher_id: int | None


class Record(BaseModel):
    id: int


class Department(Input):
    name: Name
    code: Code


class Batch(Input):
    department_id: Id
    name: str = Field(min_length=1, max_length=100)
    admission_year: int
    session_start_year: int


class Semester(Input):
    batch_id: Id
    year_number: int
    semester_in_year: int


class Teacher(Input):
    department_id: Id
    name: Name
    code: Code
    designation: str = Field(default="", max_length=100)
    email: str = Field(default="", max_length=150)
    is_guest: bool = False
    affiliation: str = Field(default="", max_length=150)


class Course(Input):
    department_id: Id
    full_code: str = Field(min_length=1, max_length=50)
    display_code: str = Field(default="", max_length=20)
    title: str = Field(min_length=1, max_length=200)
    credits: float = Field(gt=0, le=3)
    course_type: str
    course_category: str
    short_name: str | None = Field(default=None, max_length=30)


class Room(Input):
    department_id: Id | None = None
    building_name: Name
    room_name: Name
    room_type: str


class Offering(Input):
    semester_id: Id
    course_id: Id
    teacher_id: Id
    weekly_sessions: int = Field(ge=1, le=20)
    consecutive_slots: int = Field(ge=1, le=4)


class Plan(Input):
    department_id: Id
    semester_id: Id
    name: Name
    academic_session: str


class Placement(Input):
    semester_id: Id
    offering_id: Id
    room_id: Id | None = None
    day_of_week: str
    starting_slot_number: Id


class Entry(Record):
    routine_plan_id: int
    semester_id: int
    course_offering_id: int
    teacher_id: int
    room_id: int | None
    day_of_week: str
    slot_number: int
    start_time: time
    end_time: time


class TimetableEntry(BaseModel):
    routine_plan_id: int
    day_of_week: str
    slot_number: int
    start_time: time
    end_time: time
    course_code: str
    title: str
    batch: str
    semester: str
    building_name: str | None
    room_name: str | None
