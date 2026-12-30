"""Read-only suggestions and atomic confirmation for a blocked routine-grid move."""
from dataclasses import dataclass

from sqlalchemy import select, text

from database import SessionLocal
from models import Batch, Course, CourseOffering, Room, RoutineEntry, RoutinePlan, Semester, Teacher
from room_allocation import RoomAllocation
from routine_entry_service import (
    BatchBookingConflict, TeacherClash, _apply_grid_updates, _class_entries, _grid_move_layout,
    _overlaps_slots, _room_for_destination, _timing,
)
from schedule_service import format_time, get_working_days, valid_session_slots
from teacher_auth import require_admin


@dataclass(frozen=True)
class MoveRequest:
    plan_id: int
    source_id: int
    source_day: str
    source_slot: int
    target_day: str
    target_slot: int
    blocker_id: int
    teacher_clash: TeacherClash | None = None


@dataclass(frozen=True)
class MoveOption:
    batch: str
    destination: str
    changes: tuple[str, ...]
    signature: tuple


@dataclass(frozen=True)
class MoveReview:
    request: MoveRequest
    reason: str
    requested_time: str
    current: str
    existing: str
    alternatives: tuple[MoveOption, ...]
    relocations: tuple[MoveOption, ...]
    locked_reason: str


def _interval(day, start, end):
    return f'{day} · {format_time(start)}–{format_time(end)}'


def _room_name(session, room_id):
    room = session.get(Room, room_id) if room_id is not None else None
    return f'{room.building_name} / {room.room_name}' if room else 'Room unassigned'


def _class_name(session, entry):
    offering = session.get(CourseOffering, entry.course_offering_id)
    course = session.get(Course, offering.course_id)
    teacher = session.get(Teacher, offering.teacher_id)
    semester = session.get(Semester, entry.semester_id)
    batch = session.get(Batch, semester.batch_id)
    return f'{batch.name} · {course.display_code or course.full_code} · {teacher.code}'


def _describe(session, block):
    first = block[0]
    return (f'{_class_name(session, first)}\n'
            f'{_interval(first.day_of_week, first.start_time, block[-1].end_time)}\n'
            f'{_room_name(session, first.room_id)}')


def _change_lines(session, updates):
    """Show whole sessions, including any other classes displaced by a swap."""
    lines = []
    index = 0
    while index < len(updates):
        entry, day, slot, _, room_id = updates[index]
        length = session.get(CourseOffering, entry.course_offering_id).consecutive_slots
        last, _, end, *_ = updates[index + length - 1]
        lines.append(f'{_class_name(session, entry)}\n'
                     f'{_interval(entry.day_of_week, entry.start_time, last.end_time)} → '
                     f'{_interval(day, slot.start_time, end.end_time)}\n{_room_name(session, room_id)}')
        index += length
    return tuple(lines)


def _free_moves(session, plan, block, days, timing, preferred_day, preferred_number, proposed=()):
    """Try free windows only. Never displace a third class to make a suggestion."""
    slots, pause, lunch_start, lunch_end = timing
    first = block[0]
    offering = session.get(CourseOffering, first.course_offering_id)
    teacher = offering.teacher_id
    allocation = RoomAllocation(session, plan.department_id)
    occupied = session.scalars(select(RoutineEntry).where(
        RoutineEntry.routine_plan_id == plan.id,
        RoutineEntry.id.not_in([e.id for e in block]))).all()
    released = {e.id for e, *_ in proposed}
    priority = sorted(days, key=lambda d: d != preferred_day)
    starts = sorted(range(len(slots) - len(block) + 1),
                    key=lambda i: abs(slots[i].number - preferred_number))
    for day in priority:
        for i in starts:
            window = slots[i:i + len(block)]
            if day == first.day_of_week and window[0].number == first.slot_number:
                continue
            if not valid_session_slots(window, pause, lunch_start, lunch_end):
                continue
            if any(e.day_of_week == day and _overlaps_slots(e, window) for e in occupied):
                continue
            try:
                room = _room_for_destination(
                    session, plan, allocation, offering.id, teacher, first.room_id, day, window,
                    ignore_ids=released, room_override=first.room_override)
            except BatchBookingConflict:
                continue
            # The original bookings of the first batch have been released above.
            # Its new bookings must still be protected in the combined result.
            if any(d == day and _overlaps_slots(slot, window)
                   and (t == teacher or (room is not None and r == room))
                   for _, d, slot, t, r in proposed):
                continue
            updates = [(e, day, slot, teacher, room) for e, slot in zip(block, window)]
            updates.extend(proposed)
            signature = tuple((e.id, e.routine_plan_id, e.semester_id, e.course_offering_id,
                               e.day_of_week, e.slot_number, e.start_time, e.end_time, e.room_id,
                               d, slot, t, r) for e, d, slot, t, r in updates)
            label = _interval(day, window[0].start_time, window[-1].end_time)
            option = MoveOption(_class_name(session, first), label,
                                _change_lines(session, updates), signature)
            yield option, updates


def _review(session, request):
    stale = 'The routine or conflict changed. Refresh the grid and try again.'
    plan = session.get(RoutinePlan, request.plan_id)
    source = session.get(RoutineEntry, request.source_id)
    days = get_working_days(session)
    if (not plan or plan.status != 'Draft' or not source or source.routine_plan_id != plan.id
            or source.day_of_week != request.source_day or source.slot_number != request.source_slot
            or request.target_day not in days or request.source_day not in days):
        raise ValueError(stale)
    timing = _timing(session)
    block = _class_entries(session, source, *timing[1:])
    try:
        _grid_move_layout(session, plan, source, block, request.target_day, request.target_slot, timing)
    except BatchBookingConflict as conflict:
        if (conflict.entry_id != request.blocker_id or
                (request.teacher_clash and request.teacher_clash != conflict.teacher_clash)):
            raise ValueError(stale)
        reason = conflict.reason
    else:
        raise ValueError(stale)

    existing = session.get(RoutineEntry, request.blocker_id)
    other = session.get(RoutinePlan, existing.routine_plan_id)
    booked = _class_entries(session, existing, *timing[1:])
    clock = {slot.number: slot for slot in timing[0]}
    for e in block + booked:
        slot = clock.get(e.slot_number)
        if (slot is None or e.day_of_week not in days
                or (slot.start_time, slot.end_time) != (e.start_time, e.end_time)
                or e.semester_id != session.get(RoutinePlan, e.routine_plan_id).semester_id):
            raise ValueError(stale)

    # The teacher prompt offers to move only the other batch.
    alternatives = {}
    if not request.teacher_clash:
        alternatives = dict(_free_moves(session, plan, block, days, timing,
                                        request.target_day, request.target_slot))
    relocations = {}
    locked = ''
    if other.status != 'Draft':
        locked = 'The existing class is published and cannot be moved.'
    elif other.department_id != plan.department_id:
        locked = 'The existing class belongs to another department and stays in place.'
    else:
        try:
            proposed = _grid_move_layout(session, plan, source, block, request.target_day,
                                         request.target_slot, timing, ignore_ids={e.id for e in booked})
        except BatchBookingConflict:
            locked = 'Another booking also blocks the requested move.'
        else:
            relocations = dict(_free_moves(session, other, booked, days, timing,
                                           request.target_day, request.target_slot, proposed))
    target = clock[request.target_slot]
    review = MoveReview(request, reason, _interval(request.target_day, target.start_time, target.end_time),
                        _describe(session, block), _describe(session, booked),
                        tuple(alternatives), tuple(relocations), locked)
    return review, alternatives | relocations


def preview_batch_move(request):
    require_admin()
    with SessionLocal() as session:
        session.execute(text('BEGIN'))
        return _review(session, request)[0]


def confirm_batch_move(review, option):
    """Recompute under a write lock. Only commit the exact reviewed placements."""
    require_admin()
    with SessionLocal() as session:
        session.execute(text('BEGIN IMMEDIATE'))
        fresh, choices = _review(session, review.request)
        if (option not in review.alternatives + review.relocations or option not in choices
                or (fresh.current, fresh.existing, fresh.requested_time) !=
                   (review.current, review.existing, review.requested_time)):
            raise ValueError('The selected move is no longer available. Refresh the grid and try again.')
        _apply_grid_updates(session, choices[option])
        session.commit()
