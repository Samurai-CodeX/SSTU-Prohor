from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError

from database import SessionLocal
from models import Course, CourseOffering, Department, Room, RoutineEntry, RoutinePlan
from room_service import EEE_LAB_RULE, can_use_eee_lab, is_eee_lab
from teacher_auth import require_admin


COURSE_TYPES = {
    "Core Course",
    "Elective",
    "GED",
}

COURSE_CATEGORIES = {
    "Theory",
    "Lab",
}


def compute_short_name(title: str) -> str:
    """Generate smart abbreviation for course title.
    E.g.
    'Theory of Computation' -> 'ToC'
    'Digital Logic Design' -> 'DLD'
    'Differential Equation' / 'Differential Equations' -> 'DE'
    'System Analysis and Design' -> 'SAD'
    """
    if not title:
        return ""
    KNOWN = {
        "theory of computation": "ToC",
        "digital logic design": "DLD",
        "differential equation": "DE",
        "differential equations": "DE",
        "differential equations and coordinate geometry": "DECG",
        "differential equation and coordinate geometry": "DECG",
        "differential equations & coordinate geometry": "DECG",
        "system analysis and design": "SAD",
        "systems analysis and design": "SAD",
        "data structures": "DS",
        "data structure": "DS",
        "data structures and algorithms": "DSA",
        "database management systems": "DBMS",
        "database management system": "DBMS",
        "object oriented programming": "OOP",
        "object-oriented programming": "OOP",
        "artificial intelligence": "AI",
        "computer networks": "CN",
        "computer organization and architecture": "COA",
        "operating systems": "OS",
        "operating system": "OS",
        "software engineering": "SE",
        "discrete mathematics": "DM",
        "compiler design": "CD",
        "microprocessor and microcontrollers": "MPMC",
        "microprocessors and microcontrollers": "MPMC",
        "visual programming": "VP",
    }
    cleaned = title.strip().lower()
    if cleaned in KNOWN:
        return KNOWN[cleaned]
    words = title.replace("-", " ").replace("&", "and").split()
    if not words:
        return ""
    if len(words) == 1:
        return words[0][:4].upper()
    abbr = []
    for w in words:
        wl = w.lower()
        if wl in ("of", "in", "to", "for"):
            abbr.append(wl[0])
        elif wl in ("and", "&"):
            if len(words) <= 3:
                abbr.append("A")
        else:
            abbr.append(w[0].upper())
    return "".join(abbr)


def get_course_short_name(course_obj_or_dict=None, title: str = "") -> str:
    """Return explicit short_name if present (set by backend or user),
    otherwise compute it from the course title."""
    if course_obj_or_dict is not None:
        if isinstance(course_obj_or_dict, dict):
            short = course_obj_or_dict.get("short_name")
            if short and str(short).strip():
                return str(short).strip()
            title = title or course_obj_or_dict.get("title") or course_obj_or_dict.get("course_title", "")
        else:
            short = getattr(course_obj_or_dict, "short_name", None)
            if short and str(short).strip():
                return str(short).strip()
            title = title or getattr(course_obj_or_dict, "title", "")
    return compute_short_name(title)


def clean_course_values(
    full_code: str,
    display_code: str,
    title: str,
    credits: float,
    course_type: str,
    course_category: str,
    short_name: str | None = None,
) -> tuple[
    str,
    str | None,
    str,
    Decimal,
    str,
    str,
    str | None,
]:
    """Clean and validate Course input."""

    clean_full_code = full_code.strip().upper()
    clean_display_code = display_code.strip().upper()
    clean_title = title.strip()
    clean_course_type = course_type.strip()
    clean_course_category = course_category.strip()
    clean_short_name = short_name.strip() if short_name and short_name.strip() else None
    if not clean_short_name and clean_title:
        clean_short_name = compute_short_name(clean_title)

    if not clean_full_code:
        raise ValueError(
            "Full course code is required."
        )

    if not clean_title:
        raise ValueError(
            "Course title is required."
        )

    if clean_course_type not in COURSE_TYPES:
        raise ValueError(
            "Course Type must be Core Course, "
            "Elective, or GED."
        )

    if clean_course_category not in COURSE_CATEGORIES:
        raise ValueError(
            "Course Category must be Theory or Lab."
        )

    try:
        clean_credits = Decimal(
            str(credits)
        ).quantize(
            Decimal("0.01")
        )

    except InvalidOperation as error:
        raise ValueError(
            "Enter a valid credit value."
        ) from error

    if clean_credits <= 0:
        raise ValueError(
            "Credits must be greater than zero."
        )

    if clean_credits > Decimal("3.00"):
        raise ValueError(
            "Credits cannot be greater than 3.00."
        )

    return (
        clean_full_code,
        clean_display_code or None,
        clean_title,
        clean_credits,
        clean_course_type,
        clean_course_category,
        clean_short_name,
    )


def create_course(
    department_id: int,
    full_code: str,
    display_code: str,
    title: str,
    credits: float,
    course_type: str,
    course_category: str,
    short_name: str | None = None,
) -> int:
    """Validate and save a Course."""

    require_admin()
    (
        clean_full_code,
        clean_display_code,
        clean_title,
        clean_credits,
        clean_course_type,
        clean_course_category,
        clean_short_name,
    ) = clean_course_values(
        full_code,
        display_code,
        title,
        credits,
        course_type,
        course_category,
        short_name=short_name,
    )

    with SessionLocal() as session:
        department = session.get(
            Department,
            department_id,
        )

        if department is None:
            raise ValueError(
                f"Department ID {department_id} "
                "was not found."
            )

        course = Course(
            department_id=department_id,
            full_code=clean_full_code,
            display_code=clean_display_code,
            title=clean_title,
            credits=clean_credits,
            course_type=clean_course_type,
            course_category=clean_course_category,
            short_name=clean_short_name,
        )

        try:
            session.add(course)
            session.commit()
            session.refresh(course)

            return course.id

        except IntegrityError as error:
            session.rollback()
            raise ValueError(
                f"Course code '{clean_full_code}' already "
                "exists in this department."
            ) from error


def get_courses() -> list[Course]:
    """Return Courses sorted by department and code."""

    with SessionLocal() as session:
        statement = select(Course).order_by(
            Course.department_id,
            Course.full_code,
        )

        courses = session.scalars(
            statement
        ).all()

        return list(courses)


def update_course(
    course_id: int,
    department_id: int,
    full_code: str,
    display_code: str,
    title: str,
    credits: float,
    course_type: str,
    course_category: str,
    short_name: str | None = None,
) -> None:
    """Validate and update a Course."""

    require_admin()
    (
        clean_full_code,
        clean_display_code,
        clean_title,
        clean_credits,
        clean_course_type,
        clean_course_category,
        clean_short_name,
    ) = clean_course_values(
        full_code,
        display_code,
        title,
        credits,
        course_type,
        course_category,
        short_name=short_name,
    )

    with SessionLocal() as session:
        course = session.get(
            Course,
            course_id,
        )

        if course is None:
            raise ValueError(
                f"Course ID {course_id} "
                "was not found."
            )

        department = session.get(
            Department,
            department_id,
        )

        if department is None:
            raise ValueError(
                f"Department ID {department_id} "
                "was not found."
            )

        could_use_eee_lab = can_use_eee_lab(course)
        course.department_id = department_id
        course.full_code = clean_full_code
        course.display_code = clean_display_code
        course.title = clean_title
        if could_use_eee_lab and not can_use_eee_lab(course):
            scheduled = select(Room).join(RoutineEntry).join(CourseOffering).where(
                CourseOffering.course_id == course_id).distinct()
            if any(is_eee_lab(room) for room in session.scalars(scheduled)):
                raise ValueError(f'{EEE_LAB_RULE} Move this course first.')
        course.credits = clean_credits
        course.course_type = clean_course_type
        course.course_category = clean_course_category
        if hasattr(Course, "short_name"):
            course.short_name = clean_short_name

        try:
            session.commit()

        except IntegrityError as error:
            session.rollback()
            raise ValueError(
                f"Course code '{clean_full_code}' already "
                "exists in this department."
            ) from error


@dataclass(frozen=True)
class CourseDeletion:
    """The exact records an administrator reviewed before confirming."""

    admin_id: int
    courses: tuple
    offerings: tuple
    slots: tuple
    plans: tuple

    @property
    def published(self):
        return tuple(plan for plan in self.plans if plan.status == "Published")


def _course_deletion(session, course_id: int | Iterable[int], admin_id):
    ids = {course_id} if isinstance(course_id, int) else set(course_id)
    if not ids:
        raise ValueError("Select at least one course.")
    courses = tuple(session.execute(
        select(Course.__table__).where(Course.id.in_(ids)).order_by(Course.id)
    ))
    if len(courses) != len(ids):
        raise ValueError("A selected course was not found. Refresh the course list and try again.")

    offerings = tuple(session.execute(
        select(CourseOffering.id, CourseOffering.course_id, CourseOffering.semester_id, CourseOffering.teacher_id,
               CourseOffering.weekly_sessions, CourseOffering.consecutive_slots)
        .where(CourseOffering.course_id.in_(ids)).order_by(CourseOffering.id)
    ))
    slots = tuple(session.execute(
        select(RoutineEntry.id, RoutineEntry.course_offering_id, RoutineEntry.routine_plan_id,
               RoutineEntry.day_of_week, RoutineEntry.slot_number, RoutineEntry.room_id,
               RoutineEntry.teacher_id, RoutineEntry.start_time, RoutineEntry.end_time)
        .join(CourseOffering).where(CourseOffering.course_id.in_(ids))
        .order_by(RoutineEntry.id)
    ))
    plans = tuple(session.execute(
        select(RoutinePlan.id, RoutinePlan.name, RoutinePlan.academic_session,
               RoutinePlan.status, RoutinePlan.updated_at)
        .where(RoutinePlan.id.in_({slot.routine_plan_id for slot in slots}))
        .order_by(RoutinePlan.id)
    ))
    return CourseDeletion(admin_id, courses, offerings, slots, plans)


def preview_course_deletion(course_id: int | Iterable[int]) -> CourseDeletion:
    admin = require_admin()
    with SessionLocal() as session:
        # Read a consistent snapshot, then release it before showing the dialog.
        session.execute(text("BEGIN"))
        return _course_deletion(session, course_id, admin.id)


def delete_course(course_id: int | Iterable[int], *, confirmed: CourseDeletion | None = None,
                  return_to_draft: bool = False) -> None:
    """Remove the reviewed courses and their dependencies in one transaction."""
    admin = require_admin()
    with SessionLocal() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        current = _course_deletion(session, course_id, admin.id)
        if confirmed is None:
            if current.offerings or len(current.courses) > 1:
                raise ValueError("Review the selected courses and confirm deletion first.")
        elif current != confirmed:
            raise ValueError("The selected courses or linked records changed. Review them and try again.")
        if current.published and not return_to_draft:
            raise ValueError("Confirm returning the affected Published routines to Draft first.")

        ids = [course.id for course in current.courses]
        try:
            if current.plans:
                session.execute(update(RoutinePlan)
                                .where(RoutinePlan.id.in_([p.id for p in current.plans]))
                                .values(status="Draft", updated_at=datetime.now()))
            if current.slots:
                session.execute(delete(RoutineEntry).where(
                    RoutineEntry.course_offering_id.in_(
                        select(CourseOffering.id).where(CourseOffering.course_id.in_(ids)))))
            if current.offerings:
                session.execute(delete(CourseOffering).where(CourseOffering.course_id.in_(ids)))
            session.execute(delete(Course).where(Course.id.in_(ids)))
            session.commit()
        except IntegrityError as error:
            session.rollback()
            raise ValueError("Could not delete the selected courses. No changes were saved.") from error
