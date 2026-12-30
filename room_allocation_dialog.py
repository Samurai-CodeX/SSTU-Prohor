"""Admin settings for home classrooms and course-specific room requirements."""
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialogButtonBox, QFormLayout, QGroupBox,
                               QLabel, QLineEdit, QMessageBox, QVBoxLayout, QWidget)

from database import SessionLocal
from department_service import get_departments
from responsive_ui import ResponsiveDialog, prepare_page, scroll_page
from room_allocation import RoomAllocation, save_room_allocation
from styles import CARD_STYLE, DESCRIPTION_STYLE, PRIMARY_BUTTON_STYLE
from teacher_auth import AuthError, require_admin


class RoomAllocationDialog(ResponsiveDialog):
    scroll_body = False

    def __init__(self, department_id=None, parent=None):
        require_admin()
        super().__init__(parent)
        self.setWindowTitle('Room Allocation')
        self.resize(780, 680)
        outer = QVBoxLayout(self)
        self.department = QComboBox()
        for dept in get_departments():
            self.department.addItem(f'{dept.code} — {dept.name}', dept.id)
        if department_id is not None:
            self.department.setCurrentIndex(self.department.findData(department_id))
            self.department.setEnabled(False)
        outer.addWidget(self.department)
        self.body = QWidget()
        self.sections = QVBoxLayout(self.body)
        self.sections.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll_page(self.body), 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                        QDialogButtonBox.StandardButton.Cancel)
        self.save_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setStyleSheet(PRIMARY_BUTTON_STYLE)
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)
        self.department.currentIndexChanged.connect(self.load_department)
        self.load_department()

    def section(self, title, description):
        group = QGroupBox(title)
        group.setStyleSheet(CARD_STYLE)
        self.sections.addWidget(group)
        form = QFormLayout(group)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        note = QLabel(description)
        note.setStyleSheet(DESCRIPTION_STYLE)
        note.setWordWrap(True)
        form.addRow(note)
        return form

    def room_input(self, empty, selected, course=None):
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(14)
        combo.addItem(empty, None)
        for room in self.allocation.rooms.values():
            if not self.allocation.permits_course(room.id, course):
                continue
            if course and course.course_category == 'Lab' and room.room_type == 'Seminar Room':
                continue
            combo.addItem(f'{room.room_name} · {room.building_name} ({room.room_type})', room.id)
        if selected and combo.findData(selected) < 0:
            combo.addItem('Unavailable room — choose a replacement', selected)
        combo.setCurrentIndex(combo.findData(selected))
        combo.currentIndexChanged.connect(lambda: self.department.setEnabled(False))
        return combo

    def load_department(self):
        while self.sections.count():
            item = self.sections.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        dept = self.department.currentData()
        self.save_button.setEnabled(dept is not None)
        if dept is None:
            self.sections.addWidget(QLabel('Create a department first.'))
            return
        with SessionLocal() as session:
            self.allocation = RoomAllocation(session, dept)
        form = self.section('Primary classrooms',
            'Theory classes use the batch’s primary room first. A lab chosen here also becomes '
            'available for theory. Other suitable rooms can be used when needed. '
            'Lab classes prefer dedicated labs.')
        self.primary = {}
        for batch in self.allocation.batches.values():
            combo = self.room_input('No preference', self.allocation.primary.get(batch.id))
            self.primary[batch.id] = combo
            form.addRow(batch.name, combo)
        if not self.primary:
            form.addRow(QLabel('Add batches in Academic Data → Setup.'))
        self.labs = {}
        labs = [room for room in self.allocation.rooms.values() if room.room_type == 'Lab']
        if self.primary and labs:
            form = self.section('Preferred labs',
                'Choose one or more labs for each batch. Leave all unchecked to use any available '
                'lab. Course requirements take priority.')
            for batch in self.allocation.batches.values():
                self.labs[batch.id] = {}
                options = QVBoxLayout()
                for room in labs:
                    check = QCheckBox(f'{room.room_name} · {room.building_name}')
                    check.setChecked(room.id in self.allocation.labs[batch.id])
                    check.toggled.connect(lambda: self.department.setEnabled(False))
                    if room.id in self.allocation.eee_labs:
                        check.setText(f'{room.room_name} · EEE and DLD only')
                        check.setEnabled(False)
                    self.labs[batch.id][room.id] = check
                    options.addWidget(check)
                form.addRow(batch.name, options)
        note = ('Automatic scheduling uses the selected room and tries another time if it is busy. '
                'When placing or editing a class manually, admins can choose a different room.')
        if self.allocation.eee_labs:
            note += ' Automatic scheduling reserves the EEE lab for EEE and Digital Logic Design (DLD).'
        self.course_form = self.section('Required rooms for automatic scheduling', note)
        self.search = QLineEdit()
        self.search.setPlaceholderText('Search by course code or title…')
        self.course_form.addRow(self.search)
        self.required = {}
        self.filters = []
        for course in sorted(self.allocation.courses.values(),
                             key=lambda c: not self.allocation.required.get(c.id)):
            automatic = 'Automatic · EEE Lab' if course.id in self.allocation.dld_lab_courses else 'Automatic'
            combo = self.room_input(automatic, self.allocation.required.get(course.id), course)
            label = QLabel(f'{course.display_code or course.full_code} · {course.course_category}')
            label.setToolTip(course.title)
            self.required[course.id] = combo
            self.course_form.addRow(label, combo)
            self.filters.append((combo, f'{label.text()} {course.full_code} {course.title}'.casefold()))
        self.search.textChanged.connect(self.filter_courses)
        self.sections.addStretch()
        prepare_page(self.body)

    def filter_courses(self, text):
        for combo, keywords in self.filters:
            self.course_form.setRowVisible(combo, text.strip().casefold() in keywords)

    def save(self):
        try:
            save_room_allocation(self.department.currentData(),
                {key: combo.currentData() for key, combo in self.primary.items()},
                {key: combo.currentData() for key, combo in self.required.items()},
                {batch: {rid for rid, check in checks.items() if check.isChecked()}
                 for batch, checks in self.labs.items()})
        except (ValueError, AuthError) as error:
            QMessageBox.warning(self, 'Room Allocation', str(error))
            return
        self.accept()
