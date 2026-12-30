"""Review and remove selected records without bypassing academic dependencies."""
from dataclasses import dataclass

from sqlalchemy import delete, or_, select, text
from sqlalchemy.exc import IntegrityError

from database import SessionLocal
from models import (
    Batch, BatchScheduleTarget, CourseOffering, Department, DepartmentScheduleConfig,
    Room, RoutineEntry, RoutinePlan, Semester, Teacher,
)
from teacher_auth import require_admin


# Children first for explicit mixed selections from the detailed setup table.
STRUCTURE = (Semester, Batch, Department)
MODELS = (*STRUCTURE, Teacher, Room, CourseOffering, RoutinePlan)


@dataclass(frozen=True)
class DeletionReview:
    admin_id: int
    groups: tuple
    slots: tuple
    settings: tuple
    targets: tuple
    batch_semesters: tuple
    batch_offerings: tuple
    batch_plans: tuple


def _batch_contents(session, batch_ids):
    semesters = tuple(session.execute(
        select(Semester.__table__).where(Semester.batch_id.in_(batch_ids)).order_by(Semester.id)
    ))
    semester_ids = {s.id for s in semesters}
    if not semester_ids:
        return (), (), (), ()
    plans = tuple(session.execute(
        select(RoutinePlan.__table__).where(RoutinePlan.semester_id.in_(semester_ids))
        .order_by(RoutinePlan.id)
    ))
    locked = [f"{p.name} ({p.academic_session})" for p in plans if p.status != "Draft"]
    if locked:
        raise ValueError("Return these Published routines to Draft before deleting the batch:\n"
                         + "\n".join(locked) + "\nNothing was deleted.")
    offerings = tuple(session.execute(
        select(CourseOffering.__table__).where(CourseOffering.semester_id.in_(semester_ids))
        .order_by(CourseOffering.id)
    ))
    plan_ids = {p.id for p in plans}
    offering_ids = {o.id for o in offerings}
    slots = tuple(session.execute(select(RoutineEntry.__table__).where(or_(
        RoutineEntry.routine_plan_id.in_(plan_ids),
        RoutineEntry.semester_id.in_(semester_ids),
        RoutineEntry.course_offering_id.in_(offering_ids),
    )).order_by(RoutineEntry.id)))
    # Older data can reference different batches through the plan and offering.
    if any(slot.routine_plan_id not in plan_ids or slot.semester_id not in semester_ids
           or slot.course_offering_id not in offering_ids for slot in slots):
        raise ValueError("A scheduled slot links this selection to another batch. "
                         "Check the routine assignments first. Nothing was deleted.")
    return semesters, offerings, plans, slots


def _snapshot(session, admin_id, groups):
    models = {model for model, _ in groups}
    if not models or not models.issubset(MODELS) or (len(models) > 1 and not models.issubset(STRUCTURE)):
        raise ValueError("Select records from one list.")
    for model, rows in groups:
        ids = [row[0] for row in rows]
        current = tuple(session.execute(
            select(model.__table__).where(model.id.in_(ids)).order_by(model.id)
        ))
        if current != rows:
            raise ValueError("A selected record changed or was removed. Refresh and try again.")
        if model is RoutinePlan and any(p.status != "Draft" for p in current):
            raise ValueError("Only Draft routines can be deleted.")

    ids = {model: [row[0] for row in rows] for model, rows in groups}
    slots = settings = targets = ()
    semesters = offerings = plans = ()
    if Batch in ids:
        semesters, offerings, plans, slots = _batch_contents(session, ids[Batch])
    if RoutinePlan in ids:
        slots = tuple(session.execute(select(RoutineEntry.__table__).where(
            RoutineEntry.routine_plan_id.in_(ids[RoutinePlan])).order_by(RoutineEntry.id)))
    if Department in ids:
        settings = tuple(session.execute(select(DepartmentScheduleConfig.__table__).where(
            DepartmentScheduleConfig.department_id.in_(ids[Department])
        ).order_by(DepartmentScheduleConfig.department_id)))
    if ids.keys() & {Batch, Semester, RoutinePlan}:
        batch_semester_ids = {s.id for s in semesters}
        batch_plan_ids = {p.id for p in plans}
        targets = tuple(session.execute(select(BatchScheduleTarget.__table__).where(or_(
            BatchScheduleTarget.batch_id.in_(ids.get(Batch, [])),
            BatchScheduleTarget.semester_id.in_(batch_semester_ids.union(ids.get(Semester, []))),
            BatchScheduleTarget.routine_plan_id.in_(batch_plan_ids.union(ids.get(RoutinePlan, []))),
        )).order_by(BatchScheduleTarget.batch_id)))
        if Batch in ids and any(t.batch_id not in ids[Batch] and
                                (t.semester_id in batch_semester_ids or
                                 t.routine_plan_id in batch_plan_ids) for t in targets):
            raise ValueError("Another batch uses one of these schedule settings. Nothing was deleted.")
    return DeletionReview(admin_id, groups, slots, settings, targets, semesters, offerings, plans)


def preview_deletion(records):
    admin = require_admin()
    selected = {}
    for record in records:
        model = type(record)
        if model not in MODELS:
            raise ValueError("Select valid records from the same list.")
        selected.setdefault(model, {})[record.id] = tuple(
            getattr(record, column.key) for column in model.__table__.columns
        )
    groups = tuple((model, tuple(selected[model][key] for key in sorted(selected[model])))
                   for model in MODELS if model in selected)
    with SessionLocal() as session:
        session.execute(text("BEGIN"))
        return _snapshot(session, admin.id, groups)


def delete_reviewed(review, *, include_batch_data=False):
    admin = require_admin()
    if review.batch_semesters and not include_batch_data:
        raise ValueError("Confirm deletion of the batch and its linked data first.")
    with SessionLocal() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        if _snapshot(session, admin.id, review.groups) != review:
            raise ValueError("The account or linked data changed. Review the selection again.")
        try:
            if review.batch_semesters:
                # Delete only the reviewed children, preserving the shared catalog.
                session.execute(delete(BatchScheduleTarget).where(
                    BatchScheduleTarget.batch_id.in_({s.batch_id for s in review.batch_semesters})))
                if review.batch_plans:
                    plan_ids = [p.id for p in review.batch_plans]
                    session.execute(delete(RoutineEntry).where(RoutineEntry.routine_plan_id.in_(plan_ids)))
                    session.execute(delete(RoutinePlan).where(RoutinePlan.id.in_(plan_ids)))
                if review.batch_offerings:
                    session.execute(delete(CourseOffering).where(
                        CourseOffering.id.in_([o.id for o in review.batch_offerings])))
                session.execute(delete(Semester).where(
                    Semester.id.in_([s.id for s in review.batch_semesters])))
            for model, rows in review.groups:
                session.execute(delete(model).where(model.id.in_([row[0] for row in rows])))
            session.commit()
        except IntegrityError as error:
            session.rollback()
            raise ValueError("At least one selected record is still in use. "
                             "Remove its assignments or linked records first. Nothing was deleted.") from error
