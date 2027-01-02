"""Routine operations and a read-only view of the signed-in teacher's classes."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

import routine_entry_service as entries
import routine_plan_service as plans
from database import SessionLocal
from models import Batch, Course, CourseOffering, Room, RoutineEntry, RoutinePlan, Semester
from routine_conflicts import resource_plan_ids
from schedule_service import get_working_days
from . import schemas
from .auth import Session, admin_access

router = APIRouter(tags=["Routines"])
admin = APIRouter(prefix="/routines", dependencies=[Depends(admin_access)])


@router.get("/me/timetable", response_model=list[schemas.TimetableEntry])
def timetable(session: Session):
    teacher_id = session.teacher.teacher_id
    if teacher_id is None:
        raise HTTPException(403, "This account has no linked academic teacher.")
    # The offering owns the assignment, including for legacy routine entries.
    statement = (
        select(
            RoutineEntry.routine_plan_id, RoutineEntry.day_of_week, RoutineEntry.slot_number,
            RoutineEntry.start_time, RoutineEntry.end_time, Course.full_code.label("course_code"),
            Course.title, Batch.name.label("batch"), Semester.name.label("semester"),
            Room.building_name, Room.room_name,
        )
        .select_from(RoutineEntry)
        .join(RoutinePlan, RoutinePlan.id == RoutineEntry.routine_plan_id)
        .join(CourseOffering, CourseOffering.id == RoutineEntry.course_offering_id)
        .join(Course, Course.id == CourseOffering.course_id)
        .join(Semester, Semester.id == RoutineEntry.semester_id)
        .join(Batch, Batch.id == Semester.batch_id)
        .outerjoin(Room, Room.id == RoutineEntry.room_id)
        .where(
            CourseOffering.teacher_id == teacher_id,
            CourseOffering.semester_id == RoutineEntry.semester_id,
            RoutinePlan.semester_id == RoutineEntry.semester_id,
            RoutinePlan.status == plans.STATUS_PUBLISHED,
            RoutinePlan.id.in_(resource_plan_ids()),
        )
        .order_by(RoutineEntry.day_of_week, RoutineEntry.slot_number)
    )
    with SessionLocal() as db:
        return db.execute(statement).mappings().all()


@admin.get("")
def list_routines():
    return [
        {"id": plan.id, "department_id": plan.department_id, "semester_id": plan.semester_id,
         "name": plan.name, "academic_session": plan.academic_session, "status": plan.status}
        for plan in plans.get_routine_plans()
    ]


@admin.post("", status_code=201)
def create_routine(data: schemas.Plan) -> schemas.Record:
    return schemas.Record(id=plans.create_routine_plan(**data.model_dump()))


@admin.get("/slots")
def slots():
    teaching_slots, short_break = entries.get_current_slots()
    return {"working_days": get_working_days(), "slots": teaching_slots, "short_break": short_break}


@admin.get("/{plan_id}/entries", response_model=list[schemas.Entry])
def list_entries(plan_id: schemas.Id):
    return entries.get_routine_entries(plan_id)


@admin.post("/{plan_id}/entries", status_code=201)
def place(plan_id: schemas.Id, data: schemas.Placement) -> dict[str, list[int]]:
    return {"entry_ids": entries.place_course_offering(plan_id, **data.model_dump())}


@admin.post("/{plan_id}/publish", status_code=204)
def publish(plan_id: schemas.Id):
    plans.publish_routine_plan(plan_id)


@admin.post("/{plan_id}/draft", status_code=204)
def return_to_draft(plan_id: schemas.Id):
    plans.return_routine_plan_to_draft(plan_id)


router.include_router(admin)
