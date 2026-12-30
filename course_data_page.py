from directory_ui import DirectoryController
from sqlalchemy.exc import SQLAlchemyError
from teacher_auth import AuthorizationError
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QWidget,
    QLabel,
    QVBoxLayout,
    QFormLayout,
    QGroupBox,
    QComboBox,
    QLineEdit,
    QDoubleSpinBox,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
)
from ui_components import AppButton as QPushButton

from course_service import (
    create_course,
    delete_course,
    preview_course_deletion,
    get_courses,
    update_course,
    get_course_short_name,
)
from department_service import get_departments
from responsive_ui import ResponsiveRow, prepare_page

from styles import (
    CARD_STYLE,
    DANGER_BUTTON_STYLE,
    PRIMARY_BUTTON_STYLE,
    SECONDARY_BUTTON_STYLE,
    TABLE_STYLE,
    TITLE_STYLE,
)


class CourseDataPage(QWidget):
    courses_changed = Signal()
    directory: DirectoryController
    SELECT_COLUMN = 9

    def __init__(self):
        super().__init__()

        self.selected_course_id = None
        self.department_codes = {}
        self.course_records = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(20)

        title = QLabel("Courses")
        title.setWordWrap(True)
        title.setStyleSheet(TITLE_STYLE)
        layout.addWidget(title)

        course_group = QGroupBox("Course")
        course_group.setStyleSheet(CARD_STYLE)

        course_form = QFormLayout(course_group)
        course_form.setSpacing(12)

        self.department_input = QComboBox()
        course_form.addRow(
            "Department:",
            self.department_input,
        )

        self.full_code_input = QLineEdit()
        self.full_code_input.setPlaceholderText(
            "Example: CSE-2201"
        )
        self.full_code_input.setMaxLength(50)
        course_form.addRow(
            "Full Course Code:",
            self.full_code_input,
        )

        self.display_code_input = QLineEdit()
        self.display_code_input.setPlaceholderText(
            "Example: CSE 2201"
        )
        self.display_code_input.setMaxLength(20)
        course_form.addRow(
            "Display Code:",
            self.display_code_input,
        )

        self.title_input = QLineEdit()
        self.title_input.setPlaceholderText(
            "Example: Data Structures"
        )
        course_form.addRow(
            "Course Title:",
            self.title_input,
        )

        self.short_name_input = QLineEdit()
        self.short_name_input.setPlaceholderText(
            "Acronym e.g. ToC, DLD, DE, SAD (auto-generated if empty)"
        )
        self.short_name_input.setMaxLength(20)
        course_form.addRow(
            "Short Name (Acronym):",
            self.short_name_input,
        )

        self.credits_input = QDoubleSpinBox()
        self.credits_input.setRange(0.25, 3.00)
        self.credits_input.setSingleStep(0.25)
        self.credits_input.setDecimals(2)
        self.credits_input.setValue(3.00)
        course_form.addRow(
            "Credits:",
            self.credits_input,
        )

        self.course_type_input = QComboBox()
        self.course_type_input.addItems(
            [
                "Core Course",
                "Elective",
                "GED",
            ]
        )
        course_form.addRow(
            "Course Type:",
            self.course_type_input,
        )

        self.course_category_input = QComboBox()
        self.course_category_input.addItems(
            [
                "Theory",
                "Lab",
            ]
        )
        course_form.addRow(
            "Course Category:",
            self.course_category_input,
        )

        self.save_button = QPushButton("Save Course")
        self.save_button.setStyleSheet(
            PRIMARY_BUTTON_STYLE
        )
        self.save_button.clicked.connect(
            self.save_course
        )
        course_form.addRow("", self.save_button)

        layout.addWidget(course_group)

        self.course_table = QTableWidget()
        self.course_table.setStyleSheet(TABLE_STYLE)
        self.course_table.setAlternatingRowColors(True)
        self.course_table.setWordWrap(False)
        self.course_table.setColumnCount(9)
        self.course_table.setHorizontalHeaderLabels(
            [
                "ID",
                "Department",
                "Course Code",
                "Course Name",
                "Short Name",
                "Display Code",
                "Credits",
                "Course Type",
                "Category",
            ]
        )
        self.course_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.course_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.course_table.setMinimumHeight(220)
        self.course_table.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.course_table.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.course_table.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self.course_table.setHorizontalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )

        table_header = self.course_table.horizontalHeader()
        table_header.setMinimumSectionSize(55)
        for column in (0, 1, 2, 4, 5, 6, 7, 8):
            table_header.setSectionResizeMode(
                column,
                QHeaderView.ResizeMode.ResizeToContents,
            )

        table_header.setSectionResizeMode(
            3,
            QHeaderView.ResizeMode.Stretch,
        )

        layout.addWidget(self.course_table)

        button_layout = ResponsiveRow()
        button_layout.setSpacing(10)

        self.edit_button = QPushButton("✏️ Edit Selected")
        self.edit_button.setStyleSheet(SECONDARY_BUTTON_STYLE)
        self.edit_button.clicked.connect(
            self.edit_selected_course
        )
        button_layout.addWidget(self.edit_button)

        self.delete_button = QPushButton("🗑 Delete Selected")
        self.delete_button.setStyleSheet(DANGER_BUTTON_STYLE)
        self.delete_button.clicked.connect(
            self.delete_selected_course
        )
        button_layout.addWidget(self.delete_button)

        button_layout.addStretch()
        layout.addLayout(button_layout)

        self.load_departments()
        self.load_courses()
        DirectoryController(self, kind='Course', table=self.course_table, form=course_group,
                            reset=self.reset_form, edit=self.edit_selected_course, delete=self.delete_selected_course,
                            name_column=3, category_column=8, description='Check courses to delete them together. Use Shift-click to select a range.')
        prepare_page(self)

    def showEvent(self, event):
        super().showEvent(event)
        self.load_departments()
        self.load_courses()

    def load_departments(self):
        selected_department_id = (
            self.department_input.currentData()
        )

        self.department_input.clear()
        self.department_codes.clear()

        departments = get_departments()

        if not departments:
            self.department_input.addItem(
                "No departments available",
                None,
            )
            self.save_button.setEnabled(False)
            return

        for department in departments:
            self.department_codes[
                department.id
            ] = department.code

            self.department_input.addItem(
                (
                    f"{department.code} - "
                    f"{department.name}"
                ),
                department.id,
            )

        self.save_button.setEnabled(True)

        previous_index = self.department_input.findData(
            selected_department_id
        )

        if previous_index >= 0:
            self.department_input.setCurrentIndex(
                previous_index
            )

    def load_courses(self):
        if hasattr(self, "directory"):
            self.directory.capture_state()
        courses = get_courses()

        self.course_records.clear()
        self.course_table.setRowCount(len(courses))
        self.course_table.setWordWrap(False)

        for row, course in enumerate(courses):
            self.course_records[course.id] = course
            department_code = self.department_codes.get(
                course.department_id,
                f"ID {course.department_id}",
            )

            short_name = getattr(course, "short_name", None) or get_course_short_name(course, course.title)
            values = [
                str(course.id),
                department_code,
                course.full_code,
                course.title,
                short_name or "",
                course.display_code or "",
                f"{course.credits:.2f}",
                course.course_type,
                course.course_category,
            ]

            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 2:
                    item.setToolTip(f"Full Code: {course.full_code}")
                elif column == 3:
                    item.setToolTip(f"Course Title: {course.title}")
                elif column == 4:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    item.setToolTip(f"Short Name: {value}")
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                    item.setForeground(QColor("#818cf8"))
                elif column in (0, 6):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.course_table.setItem(row, column, item)

        self.course_table.resizeColumnsToContents()
        self.course_table.horizontalHeader().setSectionResizeMode(
            3,
            QHeaderView.ResizeMode.Stretch,
        )
        for row in range(self.course_table.rowCount()):
            self.course_table.setRowHeight(row, 44)
        if hasattr(self, "directory"):
            self.directory.refresh()

    def get_selected_course(self):
        course_id = self.directory.selected_id()
        if course_id is None:
            QMessageBox.warning(
                self,
                "Select One Course",
                "Select exactly one course to edit.",
            )
            return None

        course = self.course_records.get(int(course_id))

        if course is None:
            QMessageBox.warning(
                self,
                "Course Not Found",
                "The selected course could not be loaded.",
            )
            return None

        return course

    def edit_selected_course(self):
        course = self.get_selected_course()

        if course is None:
            return

        department_index = (
            self.department_input.findData(
                course.department_id
            )
        )
        type_index = (
            self.course_type_input.findText(
                course.course_type
            )
        )
        category_index = (
            self.course_category_input.findText(
                course.course_category
            )
        )

        if department_index >= 0:
            self.department_input.setCurrentIndex(
                department_index
            )

        if type_index >= 0:
            self.course_type_input.setCurrentIndex(
                type_index
            )

        if category_index >= 0:
            self.course_category_input.setCurrentIndex(
                category_index
            )

        self.selected_course_id = course.id
        self.full_code_input.setText(
            course.full_code
        )
        self.display_code_input.setText(
            course.display_code or ""
        )
        self.title_input.setText(
            course.title
        )
        self.short_name_input.setText(
            getattr(course, "short_name", "") or ""
        )
        self.credits_input.setValue(
            float(course.credits)
        )

        self.save_button.setText("Update Course")
        self.full_code_input.setFocus()

    def delete_selected_course(self):
        ids = [int(key) for key in self.directory.selected_ids()]
        if not ids:
            return

        try:
            review = preview_course_deletion(ids)
            for course in review.courses:
                shown = self.course_records.get(course.id)
                if shown is None or (course.department_id, course.full_code, course.title) != (
                    shown.department_id, shown.full_code, shown.title
                ):
                    self.load_courses()
                    raise ValueError("A selected course changed. Review your selection and try again.")

            if not self._confirm_course_deletion(review):
                return

            published = review.published
            return_to_draft = False
            if published:
                target = review.courses[0].full_code if len(ids) == 1 else f"{len(ids)} courses"
                return_to_draft = self._confirm_return_to_draft(target, published)
                if not return_to_draft:
                    return

            delete_course(ids, confirmed=review, return_to_draft=return_to_draft)

        except (ValueError, AuthorizationError) as error:
            QMessageBox.warning(
                self,
                "Cannot Delete Course",
                str(error),
            )
            return
        except SQLAlchemyError:
            QMessageBox.warning(self, "Cannot Delete Course",
                                "Could not access the database. Refresh the course list and try again.")
            return

        self.course_table.clearSelection()
        if self.selected_course_id in ids:
            self.reset_form()

        self.load_courses()
        self.courses_changed.emit()

        QMessageBox.information(
            self,
            "Course Deleted" if len(ids) == 1 else "Courses Deleted",
            "Course deleted successfully." if len(ids) == 1 else f"{len(ids)} courses deleted successfully.",
        )

    def _confirm_course_deletion(self, review):
        count = len(review.courses)
        first = review.courses[0]
        question = (f"Delete {first.full_code} — {first.title}?" if count == 1
                    else f"Delete {count} selected courses?")
        if count == 1 and not review.offerings:
            return QMessageBox.question(
                self, "Delete Course", question,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) == QMessageBox.StandardButton.Yes

        details = (
            f"Course offerings to delete across all semesters: {len(review.offerings)}\n"
            f"Scheduled slots to remove: {len(review.slots)}\n"
            f"Routines affected: {len(review.plans)}\n\n"
            "Other courses and their slots will stay in place. This cannot be undone."
        )
        if review.published:
            details += "\nYou will also need to confirm returning published routines to Draft."
        names = ""
        if count > 1:
            names = "\n".join(
                f"{self.department_codes.get(c.department_id, c.department_id)} · {c.full_code} — {c.title}"
                for c in review.courses
            )
        action = "Delete Course" if count == 1 else f"Delete {count} Courses"
        return self._confirm_deletion(question, details, "Continue" if review.published else action, names)

    def _confirm_return_to_draft(self, target, published):
        names = "\n".join(f"{p.name} ({p.academic_session})" for p in published)
        label = "routine" if len(published) == 1 else "routines"
        return self._confirm_deletion(
            f"Return {len(published)} published {label} to Draft and delete {target}?",
            "Teachers will lose access until you publish again.",
            "Return to Draft and Delete", names,
        )

    def _confirm_deletion(self, question, details, action, names=""):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Delete Course")
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(question)
        if names:
            if len(names.splitlines()) > 5:
                dialog.setDetailedText(names)
                details += "\nSee Details for the full list."
            else:
                details += f"\n\n{names}"
        dialog.setInformativeText(details)
        confirm = dialog.addButton(action, QMessageBox.ButtonRole.DestructiveRole)
        dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
        dialog.setEscapeButton(QMessageBox.StandardButton.Cancel)
        dialog.exec()
        return dialog.clickedButton() is confirm

    def save_course(self):
        department_id = (
            self.department_input.currentData()
        )

        if department_id is None:
            QMessageBox.warning(
                self,
                "Cannot Save Course",
                "Please select a valid department.",
            )
            return

        full_code = self.full_code_input.text()
        display_code = self.display_code_input.text()
        title = self.title_input.text()
        short_name = self.short_name_input.text()
        credits = self.credits_input.value()
        course_type = (
            self.course_type_input.currentText()
        )
        course_category = (
            self.course_category_input.currentText()
        )

        try:
            if self.selected_course_id is None:
                course_id = create_course(
                    department_id=department_id,
                    full_code=full_code,
                    display_code=display_code,
                    title=title,
                    credits=credits,
                    course_type=course_type,
                    course_category=course_category,
                    short_name=short_name,
                )

                message = (
                    "Course saved successfully.\n"
                    f"ID: {course_id}"
                )
            else:
                update_course(
                    course_id=self.selected_course_id,
                    department_id=department_id,
                    full_code=full_code,
                    display_code=display_code,
                    title=title,
                    credits=credits,
                    course_type=course_type,
                    course_category=course_category,
                    short_name=short_name,
                )

                message = "Course updated successfully."

        except ValueError as error:
            QMessageBox.warning(
                self,
                "Cannot Save Course",
                str(error),
            )
            return

        QMessageBox.information(
            self,
            "Success",
            message,
        )

        self.reset_form()
        self.load_courses()
        self.courses_changed.emit()

    def reset_form(self):
        self.selected_course_id = None

        self.full_code_input.clear()
        self.display_code_input.clear()
        self.title_input.clear()
        self.short_name_input.clear()
        self.credits_input.setValue(3.00)
        self.course_type_input.setCurrentIndex(0)
        self.course_category_input.setCurrentIndex(0)

        self.course_table.clearSelection()
        self.save_button.setText("Save Course")
        self.full_code_input.setFocus()
        if hasattr(self, "directory"):
            self.directory.finish_save()


def create_course_data_page() -> CourseDataPage:
    return CourseDataPage()
