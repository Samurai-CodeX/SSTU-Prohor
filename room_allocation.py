"""Department room choices shared by the solver and the routine editor."""
from sqlalchemy import delete, select, text

from database import SessionLocal
from models import (Batch, BatchLabPreference, BatchRoomPreference, Course, CourseRoomRequirement,
                    Department, Room)
from room_service import (EEE_LAB_RULE, can_use_eee_lab, is_dld_course,
                          is_eee_course, is_eee_lab, room_supports_course)
from teacher_auth import require_admin


class RoomAllocation:
    def __init__(self, session, department_id):
        department = session.get(Department, department_id)
        if department is None:
            raise ValueError('Choose a department first.')
        self.rooms = {r.id: r for r in session.scalars(select(Room).where(
            (Room.department_id == department_id) | Room.department_id.is_(None)
        ).order_by(Room.id))}
        self.batches = {b.id: b for b in session.scalars(select(Batch).where(
            Batch.department_id == department_id).order_by(Batch.admission_year, Batch.name))}
        self.courses = {c.id: c for c in session.scalars(select(Course).where(
            Course.department_id == department_id).order_by(Course.full_code))}
        self.primary = {}
        self.labs = {batch_id: set() for batch_id in self.batches}
        self.required = {}
        self.eee_labs = {r.id for r in self.rooms.values() if is_eee_lab(r)}
        self.dld_lab_courses = {c.id for c in self.courses.values()
                                if self.eee_labs and c.course_category == 'Lab' and is_dld_course(c)}
        if department.code.strip().upper() == 'CSE':
            self._campus_defaults(department_id)

        # An explicit empty selection disables a suggested campus default.
        for batch_id, room_id in session.execute(select(
                BatchRoomPreference.batch_id, BatchRoomPreference.room_id
        ).where(BatchRoomPreference.batch_id.in_(self.batches))):
            self.primary[batch_id] = None if room_id in self.eee_labs else room_id
            self.labs[batch_id].clear()
        for batch_id, room_id in session.execute(select(
                BatchLabPreference.batch_id, BatchLabPreference.room_id
        ).where(BatchLabPreference.batch_id.in_(self.batches))):
            if (room_id in self.rooms and room_id not in self.eee_labs
                    and self.rooms[room_id].room_type == 'Lab'):
                self.labs[batch_id].add(room_id)
        for course_id, room_id in session.execute(select(
                CourseRoomRequirement.course_id, CourseRoomRequirement.room_id
        ).where(CourseRoomRequirement.course_id.in_(self.courses))):
            # Ignore legacy assignments that violate the reserved lab rule.
            if self.permits_course(room_id, self.courses[course_id]):
                self.required[course_id] = room_id

    def permits_course(self, room_id, course):
        return room_id not in self.eee_labs or (course is not None and can_use_eee_lab(course))

    def needs_eee_lab(self, course):
        # Automatic DLD labs use the department's or a shared EEE lab.
        # An explicit course-specific room continues to take precedence.
        return course.id in self.dld_lab_courses and not self.required.get(course.id)

    def _campus_defaults(self, department_id):
        def find(building, name, kind):
            matches = [r.id for r in self.rooms.values() if r.department_id == department_id
                       and r.building_name.strip().casefold() == building.casefold()
                       and r.room_name.strip().casefold() == name.casefold()
                       and r.room_type == kind]
            return matches[0] if len(matches) == 1 else None

        first = find('Textile Academic Building', '401', 'Lab')
        second = find('Textile Academic Building', '402', 'Lab')
        if first and second:
            defaults = {'1st batch': first, '2nd batch': second,
                        '3rd batch': find('Abdul Majid College', 'Classroom', 'Classroom')}
            for batch in self.batches.values():
                name = batch.name.strip().casefold()
                self.primary[batch.id] = defaults.get(name)
                if name == '3rd batch':
                    self.labs[batch.id] = {first, second}
        eee_lab = find('Abdul Majid College', 'EEE', 'Lab')
        if eee_lab:
            for course in self.courses.values():
                if is_eee_course(course) and course.course_category == 'Lab':
                    self.required[course.id] = eee_lab

    @property
    def active(self):
        return any(self.primary.values()) or any(self.required.values()) or any(self.labs.values())

    def preferred(self, batch_id, course):
        if self.required.get(course.id):
            return self.required[course.id]
        if course.course_category != 'Lab':
            return self.primary.get(batch_id)
        return None

    def is_fallback(self, batch_id, course, room):
        if self.needs_eee_lab(course):
            return room.id not in self.eee_labs
        preferred = self.preferred(batch_id, course)
        if preferred:
            return room.id != preferred
        if course.course_category == 'Lab':
            labs = self.labs.get(batch_id)
            return room.id not in labs if labs else room.room_type != 'Lab'
        return False

    def choices(self, batch_id, course):
        required = self.required.get(course.id)
        if required:
            room = self.rooms.get(required)
            if (room and self.permits_course(room.id, course)
                    and (course.course_category != 'Lab' or room_supports_course(room, 'Lab'))):
                return [room]
            return []
        if self.needs_eee_lab(course):
            return [r for r in self.rooms.values() if r.id in self.eee_labs]
        # EEE and DLD theory can use the EEE lab without a required-room setting.
        dual_use = set(self.primary.values())
        rooms = [r for r in self.rooms.values()
                 if self.permits_course(r.id, course)
                 and (r.id in self.eee_labs or room_supports_course(r, course.course_category) or
                      (course.course_category != 'Lab' and r.id in dual_use))]
        return sorted(rooms, key=lambda r: (
            self.is_fallback(batch_id, course, r), course.course_category == 'Lab' and r.room_type != 'Lab', r.id))

    def suggestions(self, batch_id, course):
        """Automatic first choices, shown as hints in the manual editor."""
        if course.course_category != 'Lab' and not self.preferred(batch_id, course):
            return []
        return [room for room in self.choices(batch_id, course)
                if not self.is_fallback(batch_id, course, room)]

    def is_manual_override(self, batch_id, course, room_id):
        if room_id is None:
            return bool(self.required.get(course.id) or self.needs_eee_lab(course))
        # A move would otherwise switch a manually chosen alternative back to
        # the first available room (even for two equally preferred labs).
        choices = self.choices(batch_id, course)
        return not choices or room_id != choices[0].id or self.is_fallback(batch_id, course, choices[0])

    def validate(self, batch_id, course, room_id, *, room_override=False):
        if room_id is not None and room_id not in self.rooms:
            raise ValueError('Choose a room in this department or a shared room.')
        if room_override:
            return
        if not self.permits_course(room_id, course):
            raise ValueError(EEE_LAB_RULE)
        if self.needs_eee_lab(course) and room_id not in self.eee_labs:
            raise ValueError('DLD Lab requires an EEE lab. Check Room Allocation.')
        required = self.required.get(course.id)
        if required and (required != room_id or not self.choices(batch_id, course)):
            room = self.rooms.get(required)
            name = f'{room.building_name} / {room.room_name}' if room else 'an unavailable room'
            raise ValueError(f'{course.display_code or course.full_code} requires {name}. Check Room Allocation.')
        if self.active and room_id is not None and not any(
                room.id == room_id for room in self.choices(batch_id, course)):
            raise ValueError(f'Choose a suitable room for {course.display_code or course.full_code} in Room Allocation.')


def save_room_allocation(department_id, primary, required, labs=None):
    require_admin()
    with SessionLocal() as session:
        session.execute(text('BEGIN IMMEDIATE'))
        allocation = RoomAllocation(session, department_id)
        if not primary.keys() <= allocation.batches.keys() or not required.keys() <= allocation.courses.keys():
            raise ValueError('Choose batches and courses from this department.')
        for room_id in (*primary.values(), *required.values()):
            if room_id is not None and room_id not in allocation.rooms:
                raise ValueError('Choose a room in this department or a shared room.')
        if labs is not None:
            if not labs.keys() <= allocation.batches.keys():
                raise ValueError('Choose batches from this department.')
            allocation.labs.update(labs)
        allocation.primary.update(primary)
        allocation.required.update(required)
        if allocation.eee_labs.intersection(primary.values()):
            raise ValueError('The EEE lab is reserved. Choose another primary classroom.')
        for course_id, room_id in required.items():
            if not allocation.permits_course(room_id, allocation.courses[course_id]):
                raise ValueError(EEE_LAB_RULE)
            if room_id and not allocation.choices(None, allocation.courses[course_id]):
                raise ValueError('Lab courses require a Lab or Classroom.')
        for batch_id in primary.keys() | (labs or {}).keys():
            # Saving a batch records both settings, including explicit empty choices.
            session.merge(BatchRoomPreference(batch_id=batch_id, room_id=allocation.primary.get(batch_id)))
            session.execute(delete(BatchLabPreference).where(BatchLabPreference.batch_id == batch_id))
            for lab_id in allocation.labs[batch_id]:
                room = allocation.rooms.get(lab_id)
                if room is None or room.room_type != 'Lab':
                    raise ValueError('Choose a lab in this department or a shared lab.')
                if lab_id in allocation.eee_labs:
                    raise ValueError('The EEE lab is reserved. Choose another preferred lab.')
                session.add(BatchLabPreference(batch_id=batch_id, room_id=lab_id))
        for course_id, room_id in required.items():
            session.merge(CourseRoomRequirement(course_id=course_id, room_id=room_id))
        session.commit()
