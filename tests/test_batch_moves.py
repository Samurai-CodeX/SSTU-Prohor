from tests.isolated_db import IsolatedDBTestCase

from unittest.mock import patch
from datetime import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from batch_move_dialog import BatchMoveDialog
from batch_move_service import MoveRequest, confirm_batch_move, preview_batch_move
from batch_service import create_batch
from course_offering_service import create_course_offering
from course_service import create_course
from database import SessionLocal
from department_service import create_department
from generate_page import GeneratePage
from models import RoutineEntry
from room_service import create_room
from room_allocation import save_room_allocation
from schedule_service import save_schedule_settings
from routine_entry_service import BatchBookingConflict, move_routine_session, place_course_offering
from routine_plan_service import create_routine_plan, publish_routine_plan
from semester_service import create_semester
from teacher_auth import AuthorizationError, TeacherAuthManager, set_active_account
from teacher_service import create_teacher


class TestBatchMoves(IsolatedDBTestCase):
    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        auth = TeacherAuthManager(self.db_path)
        set_active_account(auth.setup_first_admin('ADM', 'Admin', 'admin@test.com', 'Admin1234'))
        auth.close()
        self.dept = create_department('Computing', 'CSE')
        self.teacher = create_teacher(self.dept, 'Test Teacher', 'AHW')
        self.rooms = [create_room(self.dept, 'Textile Academic Building', name, 'Lab')
                      for name in ('401', '402')]
        self.semesters, self.plans = [], []
        for i, name in enumerate(('1st Batch', '2nd Batch')):
            batch = create_batch(self.dept, name, 2023+i, 2023+i)
            semester = create_semester(batch, 1, 1)
            self.semesters.append(semester)
            self.plans.append(create_routine_plan(self.dept, name, '2026-2027', semester))

    def place(self, i, code, day, slot, length=1, teacher=None):
        course = create_course(self.dept, code, code, code, 3, 'Core Course', 'Theory')
        offering = create_course_offering(self.semesters[i], course, teacher or self.teacher, 1, length)
        return place_course_offering(self.plans[i], self.semesters[i], offering, self.rooms[i], day, slot)

    def setup_conflict(self, length=1):
        self.place(0, 'CSE 3103', 'Monday', 2, length)
        self.place(1, 'CSE 2201', 'Thursday', 1, length)

    def review(self):
        with self.assertRaises(BatchBookingConflict) as caught:
            move_routine_session(self.plans[0], 'Monday', 2, 'Thursday', 1)
        err = caught.exception
        return preview_batch_move(MoveRequest(
            self.plans[0], err.source_id, 'Monday', 2, 'Thursday', 1, err.entry_id))

    def rows(self):
        with SessionLocal() as session:
            return [(e.id, e.routine_plan_id, e.day_of_week, e.slot_number, e.room_id,
                     e.course_offering_id, e.teacher_id) for e in session.scalars(
                         select(RoutineEntry).order_by(RoutineEntry.id))]

    def test_preview_and_change_current_batch_only(self):
        self.setup_conflict()
        before = self.rows()
        review = self.review()
        self.assertEqual(self.rows(), before)
        self.assertIn('401 is free', review.reason)
        self.assertIn('1st Batch', review.current)
        self.assertIn('2nd Batch', review.existing)
        confirm_batch_move(review, review.alternatives[0])
        after = self.rows()
        self.assertEqual(after[1], before[1])
        self.assertEqual(after[0][2:5], ('Thursday', 2, self.rooms[0]))

    def test_exchange_complete_blocks_using_released_source_slots(self):
        self.setup_conflict(2)
        before = self.rows()
        review = self.review()
        option = next(o for o in review.relocations if o.destination.startswith('Monday · 10:00 AM'))
        self.assertEqual(len(option.changes), 2)
        confirm_batch_move(review, option)
        after = self.rows()
        self.assertEqual([row[2:4] for row in after],
                         [('Thursday', 1), ('Thursday', 2), ('Monday', 2), ('Monday', 3)])
        self.assertEqual([r[:2]+r[4:] for r in after], [r[:2]+r[4:] for r in before])

    def test_room_conflict_uses_required_room_and_no_unavailable_times(self):
        save_schedule_settings(time(9), time(9, 50), 50, 0,
                               working_days=['Monday', 'Thursday'], lunch_enabled=False)
        teacher = create_teacher(self.dept, 'Other Teacher', 'AM')
        for i, day in enumerate(('Monday', 'Thursday')):
            code = f'CSE 310{i}'
            course = create_course(self.dept, code, code, code, 3, 'Core Course', 'Theory')
            save_room_allocation(self.dept, {}, {course: self.rooms[0]})
            offering = create_course_offering(self.semesters[i], course, teacher if i else self.teacher, 1, 1)
            place_course_offering(self.plans[i], self.semesters[i], offering, self.rooms[0], day, 1)
        with self.assertRaises(BatchBookingConflict) as caught:
            move_routine_session(self.plans[0], 'Monday', 1, 'Thursday', 1)
        err = caught.exception
        request = MoveRequest(self.plans[0], err.source_id, 'Monday', 1, 'Thursday', 1, err.entry_id)
        review = preview_batch_move(request)
        self.assertIn('Room 401', review.reason)
        self.assertFalse(review.alternatives)
        self.assertEqual(len(review.relocations), 1)
        publish_routine_plan(self.plans[1])
        dialog = BatchMoveDialog(preview_batch_move(request))
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertIsNone(dialog.selected_option())
        dialog.close()

    def test_review_includes_displaced_class_and_rejects_double_booking(self):
        self.setup_conflict()
        teacher = create_teacher(self.dept, 'Second Teacher', 'AM')
        self.place(0, 'CSE 3104', 'Thursday', 1, teacher=teacher)
        review = self.review()
        self.assertTrue(review.relocations)
        option = review.relocations[0]
        self.assertEqual(len(option.changes), 3)
        self.assertIn('CSE 3104', '\n'.join(option.changes))
        confirm_batch_move(review, option)
        self.assertEqual([row[2:4] for row in self.rows()],
                         [('Thursday', 1), ('Thursday', 2), ('Monday', 2)])

    def test_published_and_stale_choices_protected(self):
        self.setup_conflict()
        review = self.review()
        publish_routine_plan(self.plans[1])
        before = self.rows()
        with self.assertRaises(ValueError):
            confirm_batch_move(review, review.relocations[0])
        protected = self.review()
        self.assertFalse(protected.relocations)
        self.assertIn('published', protected.locked_reason)
        self.assertTrue(protected.alternatives)
        set_active_account(None)
        with self.assertRaises(AuthorizationError):
            confirm_batch_move(protected, protected.alternatives[0])
        self.assertEqual(self.rows(), before)

    def test_new_booking_rejects_stale_option(self):
        self.setup_conflict()
        review = self.review()
        self.place(1, 'CSE 2203', 'Thursday', 2)
        before = self.rows()
        with self.assertRaises(ValueError):
            confirm_batch_move(review, review.relocations[0])
        self.assertEqual(self.rows(), before)

    def test_failure_during_second_update_rolls_back_both_plans(self):
        self.setup_conflict()
        review = self.review()
        before = self.rows()
        with self.engine.begin() as conn:
            conn.exec_driver_sql(f"""CREATE TRIGGER fail_move BEFORE UPDATE ON routine_entries
                WHEN NEW.id={before[1][0]} AND NEW.slot_number<10000
                BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        with self.assertRaises(IntegrityError):
            confirm_batch_move(review, review.relocations[0])
        self.assertEqual(self.rows(), before)

    def conflict_page(self):
        page = GeneratePage()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        page.selected_plan_id = self.plans[0]
        page.pages.setCurrentIndex(1)
        page.load_selected_grid()
        with patch.object(BatchMoveDialog, 'exec') as popup:
            page.handle_session_moved('Monday', 2, 'Thursday', 1)
            popup.assert_not_called()
        return page

    def test_teacher_clash_only_reviews_other_batch_after_consent(self):
        self.setup_conflict()
        before = self.rows()
        page = self.conflict_page()
        self.assertFalse(page.clash_actions.isHidden())
        for part in ('Teacher AHW', 'Thursday', 'CSE 2201', 'change the 2nd Batch routine'):
            self.assertIn(part, page.selection_label.text())
        page.dismiss_clash_button.click()
        self.assertTrue(page.clash_actions.isHidden())
        self.assertEqual(self.rows(), before)

        def choose(dialog):
            self.assertFalse(dialog.group.buttons())
            self.assertIn('CSE 2201', dialog.preview.text())
            self.assertIn('CSE 3103', dialog.preview.text())
            self.assertEqual(dialog.selected_option(), dialog.review.relocations[0])
            self.assertEqual(dialog.apply_button.text(), 'Apply 2 moves')
            self.assertEqual(self.rows(), before)
            dialog.apply_button.click()
            return dialog.result()

        page.handle_session_moved('Monday', 2, 'Thursday', 1)
        with patch.object(BatchMoveDialog, 'exec', choose):
            page.show_times_button.click()
        self.assertEqual([r[2:4] for r in self.rows()], [('Thursday', 1), ('Thursday', 2)])
        self.assertIn('Changes saved', page.selection_label.text())
        self.assertTrue(page.clash_actions.isHidden())

    def test_open_conflicting_routine_selects_class_and_allows_return(self):
        self.setup_conflict()
        before = self.rows()
        page = self.conflict_page()
        page.open_clash_button.click()
        self.assertEqual(page.selected_plan_id, self.plans[1])
        item = page.grid.table.currentItem()
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole)['entry_id'], before[1][0])
        self.assertTrue(page.clash_actions.isHidden())
        picker = page.department_routine_input
        picker.setCurrentIndex(picker.findData(self.plans[0]))
        self.assertEqual(page.selected_plan_id, self.plans[0])
        self.assertEqual(self.rows(), before)

    def test_published_conflicting_routine_is_not_offered_for_editing(self):
        self.setup_conflict()
        publish_routine_plan(self.plans[1])
        page = self.conflict_page()
        self.assertTrue(page.clash_actions.isHidden())
        self.assertIn('published', page.selection_label.text())

    def test_stale_suggestion_does_not_open_a_different_class(self):
        self.setup_conflict()
        page = self.conflict_page()
        move_routine_session(self.plans[1], 'Thursday', 1, 'Thursday', 3)
        page.open_clash_button.click()
        self.assertEqual(page.selected_plan_id, self.plans[0])
        self.assertTrue(page.clash_actions.isHidden())
        self.assertIn('changed', page.selection_label.text())
