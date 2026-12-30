"""Checkboxes backed by the table's native row selection, including keyboard shortcuts."""
from PySide6.QtCore import QItemSelection, QItemSelectionModel, Qt
from PySide6.QtWidgets import QAbstractItemView, QCheckBox, QHBoxLayout, QTableWidgetItem, QWidget

Flags = QItemSelectionModel.SelectionFlag


def selected_rows(table):
    return [index.row() for index in table.selectionModel().selectedRows()
            if not table.isRowHidden(index.row()) and table.item(index.row(), 0) is not None]


def selected_ids(table):
    return [int(table.item(row, 0).text()) for row in selected_rows(table)]


def select_rows(table, rows):
    selection = QItemSelection()
    for row in rows:
        if not table.isRowHidden(row):
            index = table.model().index(row, 0)
            selection.select(index, index)
    table.selectionModel().select(selection, Flags.ClearAndSelect | Flags.Rows)


def restore_ids(table, ids):
    rows = [row for row in range(table.rowCount())
            if not table.isRowHidden(row) and int(table.item(row, 0).text()) in ids]
    if len(rows) == 1:
        table.setCurrentCell(rows[0], 0, Flags.NoUpdate)
    select_rows(table, rows)


def filter_rows(table, matches):
    # Qt's Select All includes hidden rows. Keep only rows visible both
    # before and after the filter change, even when clearing a search.
    selected = set(selected_rows(table))
    visible = 0
    for row in range(table.rowCount()):
        item = table.item(row, 0)
        match = item is not None and matches(item)
        table.setRowHidden(row, not match)
        visible += int(match)
    if table.selectionModel().hasSelection():
        select_rows(table, selected)
    return visible


class RowCheckboxes:
    def __init__(self, table):
        self.table = table
        self.column = table.columnCount()
        table.insertColumn(self.column)
        table.setHorizontalHeaderItem(self.column, QTableWidgetItem("Select"))
        table.horizontalHeader().moveSection(self.column, 0)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.selectionModel().selectionChanged.connect(self._sync)

    def add(self, row, label):
        control = QWidget()
        layout = QHBoxLayout(control)
        layout.setContentsMargins(0, 0, 0, 0)
        checkbox = QCheckBox()
        checkbox.setAccessibleName(f"Select {label}")
        checkbox.setChecked(self.table.selectionModel().isRowSelected(row))
        checkbox.clicked.connect(lambda checked: self._toggle(row, checked))
        layout.addWidget(checkbox, 0, Qt.AlignmentFlag.AlignCenter)
        self.table.setCellWidget(row, self.column, control)

    def _toggle(self, row, checked):
        action = Flags.Select if checked else Flags.Deselect
        self.table.setCurrentCell(row, self.column, Flags.NoUpdate)
        self.table.selectionModel().select(self.table.model().index(row, 0), action | Flags.Rows)

    def _sync(self, selected, deselected):
        for ranges, checked in ((deselected, False), (selected, True)):
            for span in ranges:
                for row in range(span.top(), span.bottom() + 1):
                    control = self.table.cellWidget(row, self.column)
                    if control:
                        control.findChild(QCheckBox).setChecked(checked)
