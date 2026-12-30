from tests.isolated_db import IsolatedDBTestCase

from datetime import time
from PySide6.QtWidgets import QApplication
from sqlalchemy import inspect

from auto_schedule_service import auto_schedule_routine_plan
from batch_service import create_batch
from course_offering_service import create_course_offering, update_course_offering
from course_service import create_course, update_course
from database import SessionLocal, migrate_department_schedule_tables
from department_schedule_service import schedule_department
from department_service import create_department
from models import BatchLabPreference, BatchRoomPreference, CourseRoomRequirement, RoutineEntry
from room_allocation import RoomAllocation, save_room_allocation
from room_allocation_dialog import RoomAllocationDialog
from room_service import create_room, update_room
from routine_cell_dialog import RoutineCellDialog
from routine_entry_service import (get_routine_entries, place_course_offering, move_routine_session,
                                   replace_routine_entry)
from routine_plan_service import create_routine_plan, publish_routine_plan
from schedule_service import save_schedule_settings
from semester_service import create_semester
from shelf_placement_service import save_shelf_session
from teacher_auth import AuthorizationError, TeacherAuthManager, set_active_account
from teacher_service import create_teacher


class RoomAllocationTests(IsolatedDBTestCase):
    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        auth = TeacherAuthManager(self.db_path)
        set_active_account(auth.setup_first_admin('ADM', 'Admin', 'admin@test.com', 'Admin1234'))
        auth.close()
        self.dept = create_department('Computing', 'CSE')
        self.rooms = [create_room(self.dept, 'Textile Academic Building', number, 'Lab')
                      for number in ('401', '402')]
        self.eee = create_room(self.dept, 'Abdul Majid College', 'EEE', 'Lab')
        self.classroom = create_room(self.dept, 'Abdul Majid College', 'Classroom', 'Classroom')
        self.theory = create_course(self.dept, 'CSE-1101', 'CSE 1101', 'Programming', 3, 'Core Course', 'Theory')
        self.lab = create_course(self.dept, '0713 04 EEE 1202', 'EEE 1202', 'Circuits', 1.5, 'Core Course', 'Lab')
        self.batches, self.semesters, self.plans, self.teachers = [], [], [], []
        for index, name in enumerate(('1st Batch', '2nd Batch', '3rd Batch')):
            batch = create_batch(self.dept, name, 2023+index, 2023+index)
            semester = create_semester(batch, 1, 2)
            self.batches.append(batch)
            self.semesters.append(semester)
            self.plans.append(create_routine_plan(self.dept, name, '2026-2027', semester))
            self.teachers.append(create_teacher(self.dept, f'Teacher {index}', f'T{index}'))

    def offer(self, index, course, duration=1):
        return create_course_offering(self.semesters[index], course, self.teachers[index], 1, duration)

    def test_campus_defaults_and_joint_generation(self):
        for index in range(3):
            self.offer(index, self.theory)
        self.offer(2, self.lab, 2)
        ordinary = create_course(self.dept, 'CSE-1102', 'CSE 1102', 'Programming Lab', 1.5, 'Core Course', 'Lab')
        ordinary_id = self.offer(2, ordinary)
        result = schedule_department(self.dept, '2026-2027', [
            dict(batch_id=b, semester_id=s, plan_id=p)
            for b, s, p in zip(self.batches, self.semesters, self.plans)])
        self.assertTrue(result['success'], result)
        for plan, room in zip(self.plans, self.rooms):
            self.assertEqual(get_routine_entries(plan)[0].room_id, room)
        third = get_routine_entries(self.plans[2])
        self.assertEqual(sum(e.room_id == self.eee for e in third), 2)
        self.assertEqual(sum(e.room_id == self.classroom for e in third), 1)
        self.assertIn(next(e.room_id for e in third if e.course_offering_id == ordinary_id), self.rooms)

    def test_room_busy_for_second_slot_falls_back_for_entire_block(self):
        save_schedule_settings(time(9), time(11, 30), 60, 0, time(10), time(10, 30), ['Sunday'])
        other = self.offer(1, self.theory)
        place_course_offering(self.plans[1], self.semesters[1], other, self.rooms[0], 'Sunday', 2)
        offering = self.offer(0, self.theory, 2)
        result = auto_schedule_routine_plan(self.plans[0])
        self.assertTrue(result['success'], result)
        entries = get_routine_entries(self.plans[0])
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].room_id, entries[1].room_id)
        self.assertIn(entries[0].room_id, [self.rooms[1], self.classroom])
        self.assertEqual(entries[0].course_offering_id, offering)

    def test_required_room_busy_never_silently_reassigned(self):
        save_schedule_settings(time(9), time(11, 30), 60, 0, time(10), time(10, 30), ['Sunday'])
        first, second = self.offer(0, self.lab, 2), self.offer(1, self.lab)
        place_course_offering(self.plans[0], self.semesters[0], first, self.eee, 'Sunday', 1)
        with self.assertRaisesRegex(ValueError, 'Room EEE'):
            place_course_offering(self.plans[1], self.semesters[1], second, self.eee, 'Sunday', 1)
        with self.assertRaisesRegex(ValueError, 'Room EEE'):
            save_shelf_session(self.plans[1], self.semesters[1], second, 'Sunday', 1)
        self.assertFalse(auto_schedule_routine_plan(self.plans[1])['success'])
        self.assertFalse(get_routine_entries(self.plans[1]))

    def test_shelf_and_move_choose_free_room(self):
        first, second = self.offer(0, self.theory), self.offer(1, self.theory)
        place_course_offering(self.plans[1], self.semesters[1], second, self.rooms[0], 'Sunday', 1)
        save_shelf_session(self.plans[0], self.semesters[0], first, 'Sunday', 1)
        self.assertIn(get_routine_entries(self.plans[0])[0].room_id, (self.classroom, self.rooms[1]))
        move_routine_session(self.plans[0], 'Sunday', 1, 'Monday', 1)
        self.assertEqual(get_routine_entries(self.plans[0])[0].room_id, self.rooms[0])

    def test_free_401_reports_teacher_in_402_instead_of_last_fallback_room(self):
        # The unrelated booking is checked first and occupies the last fallback.
        other = self.offer(2, self.theory)
        place_course_offering(self.plans[2], self.semesters[2], other, self.classroom, 'Thursday', 1)
        busy = self.offer(1, self.theory)
        place_course_offering(self.plans[1], self.semesters[1], busy, self.rooms[1], 'Thursday', 1)
        moving = create_course_offering(self.semesters[0], self.theory, self.teachers[1], 1, 1)
        place_course_offering(self.plans[0], self.semesters[0], moving, self.rooms[0], 'Thursday', 2)
        with self.assertRaisesRegex(ValueError, 'Teacher T1 is already assigned') as error:
            move_routine_session(self.plans[0], 'Thursday', 2, 'Thursday', 1)
        self.assertIn('Textile Academic Building / 401 is free', str(error.exception))
        self.assertIn('Textile Academic Building / 402', str(error.exception))
        self.assertNotIn('Abdul Majid College', str(error.exception))
        self.assertEqual(get_routine_entries(self.plans[0])[0].slot_number, 2)
        systems = create_course(self.dept, 'CSE-3106', 'CSE 3106', 'Systems', 3, 'Core Course', 'Theory')
        available = self.offer(0, systems)
        place_course_offering(self.plans[0], self.semesters[0], available, self.rooms[0], 'Tuesday', 1)
        move_routine_session(self.plans[0], 'Tuesday', 1, 'Thursday', 1)
        moved = next(e for e in get_routine_entries(self.plans[0]) if e.course_offering_id == available)
        self.assertEqual((moved.day_of_week, moved.slot_number, moved.room_id), ('Thursday', 1, self.rooms[0]))

    def test_second_slot_teacher_conflict_takes_priority_over_first_slot_room(self):
        other = self.offer(2, self.theory)
        place_course_offering(self.plans[2], self.semesters[2], other, self.rooms[0], 'Thursday', 1)
        busy = self.offer(1, self.theory)
        place_course_offering(self.plans[1], self.semesters[1], busy, self.rooms[1], 'Thursday', 2)
        moving = create_course_offering(self.semesters[0], self.theory, self.teachers[1], 1, 2)
        with self.assertRaisesRegex(ValueError, 'Teacher T1 is already assigned') as error:
            place_course_offering(self.plans[0], self.semesters[0], moving, self.rooms[0], 'Thursday', 1)
        self.assertNotIn('401 is free', str(error.exception))
        self.assertFalse(get_routine_entries(self.plans[0]))

    def test_admin_dialog_overrides_search_and_manual_editor(self):
        offering = self.offer(0, self.theory)
        lab = self.offer(0, self.lab)
        editor = RoutineCellDialog(self.semesters[0], self.dept, 'Sunday')
        editor.course_input.setCurrentIndex(editor.course_input.findData(offering))
        self.assertEqual(editor.room_input.currentData(), self.rooms[0])
        self.assertGreaterEqual(editor.room_input.findData(self.eee), 0)
        self.assertIn('401', editor.room_suggestion.text())
        editor.course_input.setCurrentIndex(editor.course_input.findData(lab))
        self.assertEqual(editor.room_input.count(), 5)
        self.assertIn('EEE', editor.room_suggestion.text())
        self.assertNotIn('Required', editor.room_input.currentText())
        self.assertEqual(editor.room_input.currentData(), self.eee)
        editor.close()
        dialog = RoomAllocationDialog(self.dept)
        dialog.show()
        self.app.processEvents()
        dialog.search.setText('circuits')
        self.assertFalse(dialog.course_form.isRowVisible(dialog.required[self.theory]))
        self.assertTrue(dialog.course_form.isRowVisible(dialog.required[self.lab]))
        combo = dialog.primary[self.batches[0]]
        combo.setCurrentIndex(combo.findData(self.rooms[1]))
        self.assertTrue(dialog.labs[self.batches[2]][self.rooms[0]].isChecked())
        dialog.labs[self.batches[2]][self.rooms[0]].setChecked(False)
        self.assertFalse(dialog.labs[self.batches[0]][self.eee].isEnabled())
        dialog.required[self.lab].setCurrentIndex(0)
        self.assertFalse(dialog.labs[self.batches[0]][self.eee].isEnabled())
        self.assertEqual(combo.findData(self.eee), -1)
        self.assertEqual(dialog.required[self.theory].findData(self.eee), -1)
        self.assertGreaterEqual(dialog.required[self.lab].findData(self.eee), 0)
        dialog.save_button.click()
        self.assertTrue(dialog.result())
        with SessionLocal() as session:
            saved = RoomAllocation(session, self.dept)
            self.assertEqual(saved.primary[self.batches[0]], self.rooms[1])
            self.assertIsNone(saved.required[self.lab])
            self.assertEqual(saved.labs[self.batches[2]], {self.rooms[1]})
            self.assertEqual(saved.choices(self.batches[2], saved.courses[self.lab])[0].id, self.rooms[1])

    def test_foreign_room_rejected_saved_draft_preserved_and_publish_rechecked(self):
        first = self.offer(0, self.theory)
        place_course_offering(self.plans[0], self.semesters[0], first, self.rooms[0], 'Sunday', 1)
        foreign = create_room(create_department('Other', 'OT'), 'Building', '101', 'Classroom')
        with self.assertRaises(ValueError):
            save_room_allocation(self.dept, {self.batches[0]: foreign}, {})
        with self.assertRaises(ValueError):
            replace_routine_entry(get_routine_entries(self.plans[0])[0].id, first, foreign)
        save_room_allocation(self.dept, {}, {self.theory: self.rooms[1]})
        with self.assertRaisesRegex(ValueError, 'requires'):
            publish_routine_plan(self.plans[0])
        self.assertEqual(get_routine_entries(self.plans[0])[0].room_id, self.rooms[0])
        set_active_account(None)
        with self.assertRaises(AuthorizationError):
            save_room_allocation(self.dept, {}, {self.theory: None})

    def test_eee_lab_reserved_for_automatic_only_after_clearing_all_preferences(self):
        save_room_allocation(self.dept, dict.fromkeys(self.batches), {self.lab: None},
                             {b: set() for b in self.batches})
        cse_lab = create_course(self.dept, 'CSE-1102', 'CSE 1102', 'Lab', 1, 'Core Course', 'Lab')
        for course in (self.theory, cse_lab):
            offering = self.offer(0, course)
            with self.assertRaisesRegex(ValueError, 'Only EEE'):
                save_room_allocation(self.dept, {}, {course: self.eee})
            editor = RoutineCellDialog(self.semesters[0], self.dept, 'Sunday', current_offering_id=offering)
            self.assertGreaterEqual(editor.room_input.findData(self.eee), 0)
            automatic = editor.allocation.choices(self.batches[0], editor.courses[course])
            self.assertNotIn(self.eee, [room.id for room in automatic])
            editor.close()
        with self.assertRaisesRegex(ValueError, 'reserved'):
            save_room_allocation(self.dept, {self.batches[0]: self.eee}, {})
        with self.assertRaisesRegex(ValueError, 'reserved'):
            save_room_allocation(self.dept, {}, {}, {self.batches[0]: {self.eee}})
        self.assertFalse(get_routine_entries(self.plans[0]))

    def test_eee_is_never_a_fallback_for_cse_even_as_the_only_shared_lab(self):
        dept = create_department('Other', 'OT')
        batch = create_batch(dept, 'New', 2024, 2024)
        sem = create_semester(batch, 1, 2)
        plan = create_routine_plan(dept, 'Other plan', '2026-2027', sem)
        teacher = create_teacher(dept, 'Other Teacher', 'OT1')
        course = create_course(dept, 'CSE-1102', 'CSE 1102', 'Lab', 1, 'Core Course', 'Lab')
        create_course_offering(sem, course, teacher, 1, 1)
        create_room(None, 'Shared', 'EEE Lab', 'Lab')
        self.assertFalse(auto_schedule_routine_plan(plan)['success'])
        self.assertFalse(get_routine_entries(plan))

    def test_legacy_assignment_rejected_at_publish_and_repaired_on_regeneration(self):
        offering = self.offer(0, self.theory)
        place_course_offering(self.plans[0], self.semesters[0], offering, self.rooms[0], 'Sunday', 1)
        with SessionLocal() as session:
            session.add(CourseRoomRequirement(course_id=self.theory, room_id=self.eee))
            session.query(RoutineEntry).filter_by(course_offering_id=offering).update({'room_id': self.eee})
            session.commit()
        with self.assertRaisesRegex(ValueError, 'Only EEE'):
            publish_routine_plan(self.plans[0])
        self.assertTrue(auto_schedule_routine_plan(self.plans[0])['success'])
        self.assertEqual(get_routine_entries(self.plans[0])[0].room_id, self.rooms[0])

    def test_eee_theory_can_select_lab_without_requiring_it_for_every_session(self):
        update_room(self.eee, self.dept, 'Abdul Majid College', 'EEE Lab', 'Lab')
        theory = create_course(self.dept, '0713 04 EEE 1201', 'EEE 1201', 'Circuits', 3, 'Core Course', 'Theory')
        save_room_allocation(self.dept, {self.batches[2]: self.classroom},
                             {theory: None, self.lab: self.eee})
        offering = self.offer(2, theory)
        cse = self.offer(2, self.theory)
        lab = self.offer(2, self.lab)
        plan, semester = self.plans[2], self.semesters[2]
        place_course_offering(plan, semester, offering, self.classroom, 'Sunday', 1)
        entry = get_routine_entries(plan)[0]
        editor = RoutineCellDialog(semester, self.dept, 'Sunday', current_offering_id=offering,
                                   current_room_id=entry.room_id)
        self.addCleanup(editor.close)
        self.assertEqual(editor.room_input.currentData(), self.classroom)
        self.assertGreaterEqual(editor.room_input.findData(self.eee), 0)
        editor.room_input.setCurrentIndex(editor.room_input.findData(self.eee))
        replace_routine_entry(entry.id, *editor.selected_values())
        self.assertEqual(get_routine_entries(plan)[0].room_id, self.eee)

        editor.course_input.setCurrentIndex(editor.course_input.findData(cse))
        self.assertGreaterEqual(editor.room_input.findData(self.eee), 0)
        self.assertNotIn('EEE', editor.room_suggestion.text())
        editor.course_input.setCurrentIndex(editor.course_input.findData(lab))
        self.assertEqual(editor.room_input.count(), 5)
        self.assertEqual(editor.room_input.currentData(), self.eee)
        self.assertNotIn('only for EEE courses', editor.message_label.text())
        place_course_offering(plan, semester, cse, self.classroom, 'Sunday', 2)
        place_course_offering(plan, semester, lab, self.eee, 'Sunday', 3)
        publish_routine_plan(plan)

    def test_dld_lab_automatic_and_theory_manual_eee_room(self):
        update_room(self.eee, self.dept, 'Abdul Majid College', 'EEE Lab', 'Lab')
        theory = create_course(self.dept, '0713 04 CSE 2201', 'CSE 2201', 'Digital Logic Design',
                               3, 'Core Course', 'Theory', 'DLD')
        lab = create_course(self.dept, '0713 04 CSE 2202', 'CSE 2202', 'Digital Logic Design Lab',
                            1, 'Core Course', 'Lab', 'DLD-Lab')
        save_room_allocation(self.dept, {self.batches[1]: self.rooms[1]}, {theory: None, lab: None})
        lecture, practical = self.offer(1, theory), self.offer(1, lab, 2)
        plan, semester = self.plans[1], self.semesters[1]
        dialog = RoomAllocationDialog(self.dept)
        self.addCleanup(dialog.close)
        self.assertGreaterEqual(dialog.required[theory].findData(self.eee), 0)
        self.assertIn('EEE Lab', dialog.required[lab].currentText())
        editor = RoutineCellDialog(semester, self.dept, 'Sunday', current_offering_id=lecture,
                                   current_room_id=self.rooms[1])
        self.addCleanup(editor.close)
        self.assertEqual(editor.room_input.currentData(), self.rooms[1])
        editor.room_input.setCurrentIndex(editor.room_input.findData(self.eee))
        self.assertEqual(editor.selected_values(), (lecture, self.eee))
        self.assertNotIn('only for EEE courses', editor.message_label.text())
        editor.course_input.setCurrentIndex(editor.course_input.findData(practical))
        self.assertEqual(editor.room_input.count(), 5)
        self.assertEqual(editor.selected_values(), (practical, self.eee))
        self.assertIn('EEE Lab', editor.room_suggestion.text())
        self.assertGreaterEqual(editor.room_input.findData(self.rooms[1]), 0)
        result = auto_schedule_routine_plan(plan)
        self.assertTrue(result['success'], result)
        entries = get_routine_entries(plan)
        self.assertEqual([e.room_id for e in entries if e.course_offering_id == practical], [self.eee]*2)
        entry = next(e for e in entries if e.course_offering_id == lecture)
        self.assertEqual(entry.room_id, self.rooms[1])
        replace_routine_entry(entry.id, lecture, self.eee)
        with self.assertRaisesRegex(ValueError, 'Only EEE'):
            update_course(theory, self.dept, '0713 04 CSE 2201', 'CSE 2201', 'Data Link Design',
                          3, 'Core Course', 'Theory', 'DLD')
        publish_routine_plan(plan)

    def test_dld_shelf_rejects_busy_lab_and_respects_explicit_course_room(self):
        lab = create_course(self.dept, 'CSE-2202', 'CSE 2202', 'DLD-Lab', 1, 'Core Course', 'Lab')
        other = self.offer(0, self.lab)
        practical = self.offer(1, lab, 2)
        place_course_offering(self.plans[0], self.semesters[0], other, self.eee, 'Sunday', 2)
        with self.assertRaisesRegex(ValueError, 'Room EEE'):
            save_shelf_session(self.plans[1], self.semesters[1], practical, 'Sunday', 1)
        self.assertFalse(get_routine_entries(self.plans[1]))
        save_shelf_session(self.plans[1], self.semesters[1], practical, 'Monday', 1)
        self.assertEqual([e.room_id for e in get_routine_entries(self.plans[1])], [self.eee]*2)
        save_room_allocation(self.dept, {}, {lab: self.rooms[0]})
        move_routine_session(self.plans[1], 'Monday', 1, 'Tuesday', 1)
        self.assertEqual([e.room_id for e in get_routine_entries(self.plans[1])], [self.rooms[0]]*2)

    def test_eee_theory_allowed_and_renames_cannot_bypass_exclusivity(self):
        theory = create_course(self.dept, '0713 04 EEE 1201', 'EEE 1201', 'Circuits', 3, 'Core Course', 'Theory')
        save_room_allocation(self.dept, {}, {theory: self.eee})
        self.offer(0, theory)
        self.assertTrue(auto_schedule_routine_plan(self.plans[0])['success'])
        self.assertEqual(get_routine_entries(self.plans[0])[0].room_id, self.eee)
        with self.assertRaisesRegex(ValueError, 'Only EEE'):
            update_course(theory, self.dept, 'CSE-1201', 'EEE 1201', 'Circuits', 3, 'Core Course', 'Theory')
        other = self.offer(1, self.theory)
        place_course_offering(self.plans[1], self.semesters[1], other, self.rooms[0], 'Sunday', 1)
        with self.assertRaisesRegex(ValueError, 'Only EEE'):
            update_room(self.rooms[0], self.dept, 'Textile Academic Building', 'EEE Lab', 'Lab')

    def test_admin_override_survives_edit_move_fill_and_publish(self):
        offering = self.offer(0, self.theory)
        plan, semester = self.plans[0], self.semesters[0]
        place_course_offering(plan, semester, offering, self.rooms[0], 'Sunday', 1)
        entry = get_routine_entries(plan)[0]
        replace_routine_entry(entry.id, offering, self.eee)
        editor = RoutineCellDialog(semester, self.dept, 'Sunday', current_offering_id=offering,
                                   current_room_id=get_routine_entries(plan)[0].room_id)
        self.addCleanup(editor.close)
        self.assertEqual(editor.selected_values(), (offering, self.eee))
        self.assertIn('401', editor.room_suggestion.text())
        move_routine_session(plan, 'Sunday', 1, 'Monday', 1)
        update_course_offering(offering, semester, self.theory, self.teachers[0], 2, 2)
        self.assertTrue(auto_schedule_routine_plan(plan, clear_existing=False)['success'])
        entries = get_routine_entries(plan)
        manual = [e for e in entries if e.room_override]
        self.assertEqual([(e.day_of_week, e.room_id) for e in manual], [('Monday', self.eee)] * 2)
        self.assertEqual([e.room_id for e in entries if not e.room_override], [self.rooms[0]] * 2)
        publish_routine_plan(plan)
        with self.assertRaisesRegex(ValueError, 'Draft'):
            replace_routine_entry(manual[0].id, offering, self.rooms[0])

    def test_override_does_not_disable_conflict_checks_or_change_automatic_rules(self):
        first, second = self.offer(0, self.theory), self.offer(1, self.lab, 2)
        place_course_offering(self.plans[0], self.semesters[0], first, self.rooms[0], 'Sunday', 2)
        with self.assertRaisesRegex(ValueError, 'Room 401'):
            place_course_offering(self.plans[1], self.semesters[1], second, self.rooms[0], 'Sunday', 1)
        self.assertFalse(get_routine_entries(self.plans[1]))
        shared = create_room(None, 'Shared', 'Hall', 'Seminar Room')
        place_course_offering(self.plans[1], self.semesters[1], second, shared, 'Sunday', 1)
        self.assertEqual([e.room_id for e in get_routine_entries(self.plans[1])], [shared]*2)
        self.assertTrue(auto_schedule_routine_plan(self.plans[1])['success'])
        self.assertEqual([e.room_id for e in get_routine_entries(self.plans[1])], [self.eee]*2)
        set_active_account(None)
        with self.assertRaises(AuthorizationError):
            replace_routine_entry(get_routine_entries(self.plans[1])[0].id, second, shared)

    def test_override_migration_keeps_existing_rows_and_defaults_to_automatic(self):
        from sync_database import apply_tracking
        offering = self.offer(0, self.theory)
        place_course_offering(self.plans[0], self.semesters[0], offering, self.rooms[0], 'Sunday', 1)
        with self.engine.begin() as conn:
            conn.exec_driver_sql('ALTER TABLE routine_entries DROP COLUMN room_override')
        result = apply_tracking(self.db_path, backup=False, finalize_schema=True)
        self.assertTrue(result['saved_records_unchanged'])
        with self.engine.begin() as conn:
            migrate_department_schedule_tables(conn)
        restored = get_routine_entries(self.plans[0])[0]
        self.assertEqual(restored.room_id, self.rooms[0])
        self.assertFalse(restored.room_override)

    def test_migration_is_additive_and_repeatable(self):
        with self.engine.begin() as conn:
            for model in (BatchLabPreference, BatchRoomPreference, CourseRoomRequirement):
                model.__table__.drop(conn)
            migrate_department_schedule_tables(conn)
            migrate_department_schedule_tables(conn)
            for model in (BatchLabPreference, BatchRoomPreference, CourseRoomRequirement):
                self.assertTrue(inspect(conn).has_table(model.__tablename__))
