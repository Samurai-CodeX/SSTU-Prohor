"""Exercise the shared admin delete workflow against isolated SQLite databases."""
from tests.isolated_db import IsolatedDBTestCase

from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QMessageBox

from batch_service import create_batch, get_batches
from bulk_delete_service import delete_reviewed, preview_deletion
from course_offering_data_page import CourseOfferingDataPage
from course_offering_service import create_course_offering, get_course_offerings
from course_service import create_course, get_courses
from database import SessionLocal
from department_batch_setup_page import DepartmentBatchSetupPage
from department_service import create_department
from generate_page import GeneratePage
from models import BatchScheduleTarget
from room_data_page import RoomDataPage
from room_service import create_room, get_rooms, update_room
from routine_entry_service import get_routine_entries, place_course_offering
from routine_plan_service import create_routine_plan, get_routine_plans, publish_routine_plan
from routines_page import RoutinesPage
from semester_service import create_semester, get_semesters
from teacher_auth import AuthorizationError, TeacherAuthManager, set_active_account
from teacher_data_page import TeacherDataPage
from teacher_service import create_teacher, get_teachers


class TestBulkDeletion(IsolatedDBTestCase):
    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.auth = TeacherAuthManager(self.db_path)
        self.admin = self.auth.setup_first_admin('ADM', 'Admin', 'admin@test.com', 'Admin1234')
        set_active_account(self.admin)
        self.pages = []
        self.dept = create_department('Computing', 'CSE')
        self.batch = create_batch(self.dept, 'Main', 2025, 2025)
        self.sem = create_semester(self.batch, 1, 1)

    def tearDown(self):
        for page in self.pages:
            page.close()
            page.deleteLater()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.auth.close()
        super().tearDown()

    def show(self, cls):
        page = cls()
        self.pages.append(page)
        page.resize(1250, 850)
        page.show()
        self.app.processEvents()
        return page

    def populate(self):
        self.rooms = []
        self.teachers = []
        self.offerings = []
        for i in range(3):
            self.rooms.append(create_room(self.dept, 'Main', str(100 + i), 'Classroom'))
            self.teachers.append(create_teacher(self.dept, f'Teacher {i}', f'T{i}'))
            course = create_course(self.dept, f'CSE-{i}', f'CSE {i}', f'Course {i}', 3, 'Core Course', 'Theory')
            self.offerings.append(create_course_offering(self.sem, course, self.teachers[i], 1, 1))

    def select(self, table, checkboxes, keys):
        table.clearSelection()
        for row in range(table.rowCount()):
            if int(table.item(row, 0).text()) in keys:
                table.cellWidget(row, checkboxes.column).findChild(QCheckBox).click()
        self.assertEqual(len(table.selectionModel().selectedRows()), len(keys))

    def confirm(self, button, *, blocked=False):
        self.assertTrue(button.isEnabled())
        with patch.object(QMessageBox, 'exec', return_value=QMessageBox.StandardButton.Yes) as dialog, \
             patch.object(QMessageBox, 'information'), patch.object(QMessageBox, 'warning') as warning:
            button.click()
            dialog.assert_called_once()
            self.assertEqual(warning.call_count, int(blocked))

    def test_directories_cancel_restrict_refresh_and_delete_once(self):
        self.populate()
        for cls, keys, getter, signal in (
            (TeacherDataPage, self.teachers, get_teachers, 'teachers_changed'),
            (CourseOfferingDataPage, self.offerings, get_course_offerings, 'offerings_changed'),
            (TeacherDataPage, self.teachers, get_teachers, 'teachers_changed'),
            (RoomDataPage, self.rooms, get_rooms, 'rooms_changed'),
        ):
            page = self.show(cls)
            directory = page.directory
            changes = QSignalSpy(getattr(page, signal))
            self.select(directory.table, directory.checkboxes, keys[:2])
            self.assertFalse(page.edit_button.isEnabled())
            self.assertIn('(2)', page.delete_button.text())
            with patch.object(QMessageBox, 'exec', return_value=QMessageBox.StandardButton.Cancel):
                page.delete_button.click()
            self.assertEqual(changes.count(), 0)
            self.assertEqual({r.id for r in getter()}, set(keys))
            blocked = cls is TeacherDataPage and len(get_course_offerings()) == 3
            self.confirm(page.delete_button, blocked=blocked)
            self.assertEqual(changes.count(), 0 if blocked else 1)
            self.assertEqual({r.id for r in getter()}, set(keys if blocked else keys[2:]))
            self.assertEqual(page.delete_button.isEnabled(), blocked)

    def test_filtered_room_selection_survives_reordering_and_reviews_only_visible_rows(self):
        self.populate()
        page = self.show(RoomDataPage)
        directory = page.directory
        self.select(directory.table, directory.checkboxes, self.rooms[:2])
        extra = create_room(self.dept, 'Annex', '001', 'Classroom')
        page.load_rooms()
        self.assertEqual(set(directory.selected_ids()), set(map(str, self.rooms[:2])))
        directory.search.setText('100')
        QTest.qWait(320)
        self.assertEqual(directory.selected_id(), str(self.rooms[0]))
        directory.search.clear()
        QTest.qWait(320)
        self.assertEqual(directory.selected_id(), str(self.rooms[0]))
        self.select(directory.table, directory.checkboxes, self.rooms[:2])
        dialogs = []

        def respond():
            dialog = self.app.activeModalWidget()
            dialogs.append((dialog.informativeText(), dialog.defaultButton().text()))
            dialog.button(QMessageBox.StandardButton.Yes).click()

        QTimer.singleShot(0, respond)
        with patch.object(QMessageBox, 'information'):
            page.delete_button.click()
        self.assertEqual(len(dialogs), 1)
        details, default = dialogs[0]
        self.assertIn('100', details)
        self.assertIn('101', details)
        self.assertNotIn('102', details)
        self.assertIn('Cancel', default)
        self.assertEqual(set(page.room_records), {extra, self.rooms[2]})

    def test_hierarchy_separate_levels_and_detailed_multi_selection(self):
        depts = [create_department(f'Department {i}', f'D{i}') for i in range(2)]
        batches = [create_batch(d, f'Batch {i}', 2026, 2026) for i, d in enumerate(depts)]
        terms = [create_semester(b, 2, 1) for b in batches]
        page = self.show(DepartmentBatchSetupPage)
        hierarchy = page.hierarchy
        changed = QSignalSpy(page.structure_changed)
        for key in depts:
            hierarchy.checkboxes['department', key].click()
        hierarchy.search.setText('Department 0')
        QTest.qWait(320)
        hierarchy.search.clear()
        QTest.qWait(320)
        self.assertEqual(hierarchy._checked(), [('department', depts[0])])
        for mode, kind, keys in [(2, 'semester', terms), (1, 'batch', batches), (0, 'department', depts)]:
            hierarchy.tabs.setCurrentIndex(mode)
            self.assertFalse(hierarchy.delete_button.isEnabled())
            for key in keys:
                checkbox = hierarchy.checkboxes[kind, key]
                self.assertTrue(checkbox.isVisible())
                checkbox.click()
            self.assertIn('(2)', hierarchy.delete_button.text())
            self.confirm(hierarchy.delete_button)
            self.assertFalse(hierarchy.delete_button.isEnabled())
            self.assertFalse(set(keys) & getattr(page, f'{kind}_records').keys())
        self.assertEqual(changed.count(), 3)
        empty = create_department('Empty', 'EMP')
        page.load_all_data()
        hierarchy.tabs.setCurrentIndex(3)
        page.table.selectAll()
        self.assertFalse(page.btn_edit_selected.isEnabled())
        self.confirm(page.btn_delete_selected)
        self.assertNotIn(empty, page.department_records)
        self.assertIn(self.batch, page.batch_records)
        self.assertFalse(page.semester_records)
        self.assertEqual(changed.count(), 4)

    def test_batches_with_a_saved_semester_but_no_routine(self):
        empty = create_batch(self.dept, 'Empty', 2026, 2026)
        keep = create_batch(self.dept, 'Keep', 2024, 2024)
        with SessionLocal() as session:
            session.add(BatchScheduleTarget(batch_id=self.batch, semester_id=self.sem, routine_plan_id=None))
            session.commit()
        page = self.show(DepartmentBatchSetupPage)
        page.hierarchy.tabs.setCurrentIndex(1)
        for key in (self.batch, empty):
            page.hierarchy.checkboxes['batch', key].click()
        self.confirm(page.hierarchy.delete_button)
        self.assertEqual([b.id for b in get_batches()], [keep])
        self.assertFalse(get_semesters())
        with SessionLocal() as session:
            self.assertIsNone(session.get(BatchScheduleTarget, self.batch))

    def scheduled_batch(self):
        self.populate()
        plan = create_routine_plan(self.dept, 'Demo plan', '2025-2026', self.sem)
        place_course_offering(plan, self.sem, self.offerings[0], self.rooms[0], 'Monday', 1)
        with SessionLocal() as session:
            session.add(BatchScheduleTarget(batch_id=self.batch, semester_id=self.sem, routine_plan_id=plan))
            session.commit()
        return plan

    def test_batch_confirmation_cancel_and_delete_just_its_linked_records(self):
        plan = self.scheduled_batch()
        create_semester(self.batch, 1, 2)
        other = create_batch(self.dept, 'Keep', 2026, 2026)
        term = create_semester(other, 1, 1)
        offering = create_course_offering(term, get_courses()[0].id, self.teachers[0], 1, 1)
        keep = create_routine_plan(self.dept, 'Keep plan', '2025-2026', term)
        place_course_offering(keep, term, offering, self.rooms[0], 'Sunday', 1)
        page = self.show(DepartmentBatchSetupPage)
        changed = QSignalSpy(page.structure_changed)
        review = preview_deletion([page.batch_records[self.batch]])
        with self.assertRaisesRegex(ValueError, 'Confirm'):
            delete_reviewed(review)
        dialogs = []

        def respond(action):
            dialog = self.app.activeModalWidget()
            dialogs.append((dialog.informativeText(), dialog.defaultButton().text()))
            dialog.button(action).click()

        for action in (QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes):
            QTimer.singleShot(0, lambda: respond(action))
            with patch.object(QMessageBox, 'warning') as warning:
                page.delete_context('batch', self.batch)
                warning.assert_not_called()
            if action == QMessageBox.StandardButton.Cancel:
                self.assertEqual(preview_deletion([page.batch_records[self.batch]]), review)
                self.assertEqual(changed.count(), 0)
        self.assertEqual(changed.count(), 1)
        self.assertEqual(dialogs[0], dialogs[1])
        self.assertIn('Cancel', dialogs[0][1])
        for line in ('Semesters to delete: 2', 'Course offerings to delete: 3',
                     'Draft routines to delete: 1', 'Scheduled slots to remove: 1',
                     'Schedule settings to remove: 1', 'Demo plan'):
            self.assertIn(line, dialogs[0][0])
        self.assertEqual(set(page.batch_records), {other})
        self.assertEqual([s.id for s in get_semesters()], [term])
        self.assertEqual([o.id for o in get_course_offerings()], [offering])
        self.assertEqual([p.id for p in get_routine_plans()], [keep])
        self.assertFalse(get_routine_entries(plan))
        self.assertEqual(len(get_routine_entries(keep)), 1)
        self.assertEqual(len(get_courses()), 3)
        self.assertEqual({t.id for t in get_teachers()}, set(self.teachers))
        self.assertEqual({r.id for r in get_rooms()}, set(self.rooms))
        with SessionLocal() as session:
            self.assertIsNone(session.get(BatchScheduleTarget, self.batch))

    def test_multi_batch_delete_rejects_stale_and_published_data(self):
        plan = self.scheduled_batch()
        other = create_batch(self.dept, 'Other', 2026, 2026)
        review = preview_deletion(get_batches())
        create_semester(other, 1, 1)
        with self.assertRaisesRegex(ValueError, 'changed'):
            delete_reviewed(review, include_batch_data=True)
        updated = preview_deletion(get_batches())
        publish_routine_plan(plan)
        with self.assertRaisesRegex(ValueError, 'Published'):
            delete_reviewed(updated, include_batch_data=True)
        with self.assertRaisesRegex(ValueError, 'Demo plan'):
            preview_deletion(get_batches())
        self.assertEqual(len(get_batches()), 2)
        self.assertEqual(len(get_routine_entries(plan)), 1)

    def test_batch_failure_rolls_back_children_and_schedule(self):
        self.scheduled_batch()
        review = preview_deletion(get_batches())
        from database import engine
        with engine.begin() as connection:
            connection.exec_driver_sql("""CREATE TRIGGER fail_batch BEFORE DELETE ON batches
                BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        with self.assertRaisesRegex(ValueError, 'Nothing was deleted'):
            delete_reviewed(review, include_batch_data=True)
        self.assertEqual(preview_deletion(get_batches()), review)

    def test_in_use_room_and_stale_selection_cannot_partially_delete(self):
        self.populate()
        plan = create_routine_plan(self.dept, 'Test', '2025-2026', self.sem)
        place_course_offering(plan, self.sem, self.offerings[1], self.rooms[1], 'Sunday', 1)
        review = preview_deletion(get_rooms())
        set_active_account(None)
        with self.assertRaises(AuthorizationError):
            delete_reviewed(review)
        set_active_account(self.admin)
        with self.assertRaisesRegex(ValueError, 'still in use'):
            delete_reviewed(review)
        self.assertEqual(len(get_rooms()), 3)
        self.assertEqual(len(get_routine_entries(plan)), 1)
        update_room(self.rooms[0], self.dept, 'Main', 'New', 'Classroom')
        with self.assertRaisesRegex(ValueError, 'changed'):
            delete_reviewed(review)
        self.assertEqual(len(get_rooms()), 3)

    def test_both_routine_lists_protect_published_and_remove_only_selected_drafts(self):
        self.populate()
        published = create_routine_plan(self.dept, 'Published', '2025-2026', self.sem)
        place_course_offering(published, self.sem, self.offerings[0], self.rooms[0], 'Sunday', 1)
        publish_routine_plan(published)
        for cls in (RoutinesPage, GeneratePage):
            drafts = [create_routine_plan(self.dept, f'Draft {i}', '2025-2026', self.sem) for i in range(2)]
            review = preview_deletion([p for p in get_routine_plans() if p.id in drafts])
            place_course_offering(drafts[0], self.sem, self.offerings[1], self.rooms[1], 'Monday', 1)
            with self.assertRaisesRegex(ValueError, 'changed'):
                delete_reviewed(review)
            with self.assertRaisesRegex(ValueError, 'Draft'):
                preview_deletion(get_routine_plans())
            page = self.show(cls)
            if cls is RoutinesPage:
                table, boxes = page.table, page.checkboxes
            else:
                table, boxes = page.plans_table, page.plan_checkboxes
            table.selectAll()
            self.assertFalse(page.delete_button.isEnabled())
            self.select(table, boxes, drafts)
            self.assertFalse(page.edit_button.isEnabled())
            self.confirm(page.delete_button)
            self.assertEqual([p.id for p in get_routine_plans()], [published])
            self.assertEqual(len(get_routine_entries(published)), 1)
            self.assertFalse(get_routine_entries(drafts[0]))
