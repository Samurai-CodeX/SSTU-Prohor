"""Academic catalog operations delegate validation and commits to desktop services."""
from fastapi import APIRouter, Depends

import batch_service
import course_offering_service
import course_service
import department_service
import room_service
import semester_service
import teacher_service
from . import schemas
from .auth import admin_access

router = APIRouter(tags=["Academic data"], dependencies=[Depends(admin_access)])


def records(rows, schema, *extra_fields):
    # Legacy records can contain NULLs even for required new-record fields.
    fields = ("id", *schema.model_fields, *extra_fields)
    return [{key: getattr(row, key) for key in fields} for row in rows]


@router.get("/departments")
def list_departments():
    return records(department_service.get_departments(), schemas.Department)


@router.post("/departments", status_code=201)
def create_department(data: schemas.Department) -> schemas.Record:
    return schemas.Record(id=department_service.create_department(**data.model_dump()))


@router.put("/departments/{record_id}", status_code=204)
def update_department(record_id: schemas.Id, data: schemas.Department):
    department_service.update_department(record_id, **data.model_dump())


@router.delete("/departments/{record_id}", status_code=204)
def delete_department(record_id: schemas.Id):
    department_service.delete_department(record_id)


@router.get("/batches")
def list_batches():
    return records(batch_service.get_batches(), schemas.Batch)


@router.post("/batches", status_code=201)
def create_batch(data: schemas.Batch) -> schemas.Record:
    return schemas.Record(id=batch_service.create_batch(**data.model_dump()))


@router.put("/batches/{record_id}", status_code=204)
def update_batch(record_id: schemas.Id, data: schemas.Batch):
    batch_service.update_batch(record_id, **data.model_dump())


@router.delete("/batches/{record_id}", status_code=204)
def delete_batch(record_id: schemas.Id):
    batch_service.delete_batch(record_id)


@router.get("/semesters")
def list_semesters():
    return records(semester_service.get_semesters(), schemas.Semester, "name", "number")


@router.post("/semesters", status_code=201)
def create_semester(data: schemas.Semester) -> schemas.Record:
    return schemas.Record(id=semester_service.create_semester(**data.model_dump()))


@router.put("/semesters/{record_id}", status_code=204)
def update_semester(record_id: schemas.Id, data: schemas.Semester):
    semester_service.update_semester(record_id, **data.model_dump())


@router.delete("/semesters/{record_id}", status_code=204)
def delete_semester(record_id: schemas.Id):
    semester_service.delete_semester(record_id)


@router.get("/teachers")
def list_teachers():
    return records(teacher_service.get_teachers(), schemas.Teacher)


@router.post("/teachers", status_code=201)
def create_teacher(data: schemas.Teacher) -> schemas.Record:
    return schemas.Record(id=teacher_service.create_teacher(**data.model_dump()))


@router.put("/teachers/{record_id}", status_code=204)
def update_teacher(record_id: schemas.Id, data: schemas.Teacher):
    teacher_service.update_teacher(record_id, **data.model_dump())


@router.delete("/teachers/{record_id}", status_code=204)
def delete_teacher(record_id: schemas.Id):
    teacher_service.delete_teacher(record_id)


@router.get("/courses")
def list_courses():
    return records(course_service.get_courses(), schemas.Course)


@router.post("/courses", status_code=201)
def create_course(data: schemas.Course) -> schemas.Record:
    return schemas.Record(id=course_service.create_course(**data.model_dump()))


@router.put("/courses/{record_id}", status_code=204)
def update_course(record_id: schemas.Id, data: schemas.Course):
    course_service.update_course(record_id, **data.model_dump())


@router.delete("/courses/{record_id}", status_code=204)
def delete_course(record_id: schemas.Id):
    course_service.delete_course(record_id)


@router.get("/rooms")
def list_rooms():
    return records(room_service.get_rooms(), schemas.Room)


@router.post("/rooms", status_code=201)
def create_room(data: schemas.Room) -> schemas.Record:
    return schemas.Record(id=room_service.create_room(**data.model_dump()))


@router.put("/rooms/{record_id}", status_code=204)
def update_room(record_id: schemas.Id, data: schemas.Room):
    room_service.update_room(record_id, **data.model_dump())


@router.delete("/rooms/{record_id}", status_code=204)
def delete_room(record_id: schemas.Id):
    room_service.delete_room(record_id)


@router.get("/offerings")
def list_offerings():
    return records(course_offering_service.get_course_offerings(), schemas.Offering)


@router.post("/offerings", status_code=201)
def create_offering(data: schemas.Offering) -> schemas.Record:
    return schemas.Record(id=course_offering_service.create_course_offering(**data.model_dump()))


@router.put("/offerings/{record_id}")
def update_offering(record_id: schemas.Id, data: schemas.Offering):
    return course_offering_service.update_course_offering(record_id, **data.model_dump())


@router.delete("/offerings/{record_id}", status_code=204)
def delete_offering(record_id: schemas.Id):
    course_offering_service.delete_course_offering(record_id)
