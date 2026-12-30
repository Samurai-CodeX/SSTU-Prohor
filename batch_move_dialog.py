"""Choose which batch should give up the requested teaching time."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialogButtonBox, QGroupBox,
                               QLabel, QRadioButton, QVBoxLayout, QWidget)

from responsive_ui import ResponsiveDialog, scroll_page
from styles import (ACCENT, BG_INSET, BORDER, CARD_STYLE, DESCRIPTION_STYLE,
                    PRIMARY_BUTTON_STYLE, SECTION_TITLE_STYLE)


class BatchMoveDialog(ResponsiveDialog):
    scroll_body = False

    def __init__(self, review, parent=None):
        super().__init__(parent)
        self.review = review
        self.relocate_only = review.request.teacher_clash is not None
        self.setWindowTitle('Resolve schedule conflict')
        self.resize(680, 470 if self.relocate_only else 670)
        outer = QVBoxLayout(self)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        outer.addWidget(scroll_page(body), 1)
        heading = ('Choose a new time for the conflicting class' if self.relocate_only
                   else 'Which batch should move to another time?')
        self.label(layout, heading, SECTION_TITLE_STYLE)
        self.label(layout, f'Requested time · {review.requested_time}\n{review.reason}')

        self.group = QButtonGroup(self)
        self.options = (review.alternatives, review.relocations)
        if self.relocate_only:
            self.label(layout, review.existing, DESCRIPTION_STYLE)
        else:
            self.add_batch_choices(layout)

        self.times = QComboBox()
        self.times.setAccessibleName('Available times')
        self.times.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.times.setMinimumContentsLength(18)
        self.label(layout, 'Available times', SECTION_TITLE_STYLE)
        layout.addWidget(self.times)
        self.preview = self.label(layout, '')
        layout.addStretch()
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel |
                                        QDialogButtonBox.StandardButton.Apply)
        self.apply_button = self.buttons.button(QDialogButtonBox.StandardButton.Apply)
        self.apply_button.setStyleSheet(PRIMARY_BUTTON_STYLE)
        self.apply_button.clicked.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)
        self.group.idToggled.connect(self.select_batch)
        self.times.currentIndexChanged.connect(self.refresh_preview)
        if self.relocate_only:
            self.select_batch(1, True)
            if not review.relocations:
                self.times.setEnabled(False)
                self.preview.setText(review.locked_reason or 'No free time fits this entire class.')
        elif any(self.options):
            self.group.button(0 if review.alternatives else 1).setChecked(True)
        else:
            self.times.setEnabled(False)
            self.refresh_preview()
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)

    def add_batch_choices(self, layout):
        review = self.review
        for index, description in enumerate((review.current, review.existing)):
            title, time, room = description.split('\n', 2)
            card = QGroupBox()
            card.setStyleSheet(CARD_STYLE)
            content = QVBoxLayout(card)
            content.setContentsMargins(14, 12, 14, 12)
            radio = QRadioButton('Move ' + title.replace('&', '&&'))
            radio.setStyleSheet(f'''
                QRadioButton {{ background: transparent; font-weight: 600; spacing: 8px; padding: 4px; }}
                QRadioButton::indicator {{ width: 16px; height: 16px; border-radius: 9px;
                    background: {BG_INSET}; border: 1px solid {BORDER}; }}
                QRadioButton::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
                QRadioButton:focus {{ color: {ACCENT}; }}
            ''')
            self.group.addButton(radio, index)
            content.addWidget(radio)
            self.label(content, f'{time} · {room}', DESCRIPTION_STYLE)
            if not self.options[index]:
                radio.setEnabled(False)
                detail = (review.locked_reason if index else '') or 'No free time fits this entire class.'
            elif index == 0:
                detail = 'Keep the other batch at the requested time.'
            else:
                detail = 'Give the requested time to the class you dragged.'
            self.label(content, detail)
            layout.addWidget(card)

    @staticmethod
    def label(layout, text, style=''):
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        if style:
            label.setStyleSheet(style)
        layout.addWidget(label)
        return label

    def select_batch(self, index, checked):
        if checked:
            self.times.clear()
            self.times.addItems([option.destination for option in self.options[index]])
            self.refresh_preview()

    def selected_option(self):
        batch = 1 if self.relocate_only else self.group.checkedId()
        row = self.times.currentIndex()
        if batch >= 0 and row >= 0:
            return self.options[batch][row]
        return None

    def refresh_preview(self):
        option = self.selected_option()
        self.apply_button.setEnabled(option is not None)
        if option is None:
            self.preview.setText('No available move. Both routines will stay unchanged.')
            self.apply_button.setText('Apply changes')
            return
        count = len(option.changes)
        self.apply_button.setText('Move class' if count == 1 else f'Apply {count} moves')
        self.preview.setText('\n\n'.join(option.changes))
