"""Shared confirmation for admin-only selections outside the course catalog."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox
from sqlalchemy.exc import SQLAlchemyError

from bulk_delete_service import delete_reviewed, preview_deletion
from models import Batch, RoutinePlan
from teacher_auth import AuthorizationError


def confirm_delete(parent, items, label):
    """Items pair each displayed record with its human-readable description."""
    if not items:
        return False
    try:
        review = preview_deletion(record for record, _ in items)
        names = "\n".join(name for _, name in items)
        linked_batch = bool(review.batch_semesters)
        if len(items) == 1 and not (review.settings or review.targets or review.slots or linked_batch):
            answer = QMessageBox.question(
                parent, f"Delete {label}", f"Delete {names}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        else:
            dialog = QMessageBox(parent)
            dialog.setIcon(QMessageBox.Icon.Warning)
            dialog.setTextFormat(Qt.TextFormat.PlainText)
            dialog.setWindowTitle("Delete Selected")
            if all(isinstance(record, Batch) for record, _ in items):
                label = "Batch" if len(items) == 1 else "Batches"
            subject = f"this {label.lower()}" if len(items) == 1 else f"{len(items)} selected {label.lower()}"
            dialog.setText(f"Delete {subject} and linked data?" if linked_batch else f"Delete {subject}?")
            details = []
            if linked_batch:
                details.extend([
                    f"Semesters to delete: {len(review.batch_semesters)}",
                    f"Course offerings to delete: {len(review.batch_offerings)}",
                    f"Draft routines to delete: {len(review.batch_plans)}",
                    f"Scheduled slots to remove: {len(review.slots)}",
                ])
                for plan in review.batch_plans:
                    names += f"\nDraft · {plan.name} ({plan.academic_session})"
            if isinstance(items[0][0], RoutinePlan):
                details.append(f"Scheduled slots to remove: {len(review.slots)}")
                if review.targets:
                    details.append(f"Batch routine links to clear: {len(review.targets)}")
            elif review.settings or review.targets:
                details.append(f"Schedule settings to remove: {len(review.settings) + len(review.targets)}")
            if linked_batch:
                details.append("Courses, teachers and rooms will be kept.")
            details.append("This cannot be undone.")
            if len(names.splitlines()) > 5:
                dialog.setDetailedText(names)
                details.append("See Details for the full list.")
            else:
                details.append("\n" + names)
            dialog.setInformativeText("\n".join(details))
            dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
            action = f"Delete {label} and Data" if linked_batch else f"Delete {len(items)} {label}"
            dialog.button(QMessageBox.StandardButton.Yes).setText(action)
            dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
            dialog.setEscapeButton(QMessageBox.StandardButton.Cancel)
            answer = dialog.exec()
        if answer != QMessageBox.StandardButton.Yes:
            return False
        delete_reviewed(review, include_batch_data=linked_batch)
        return True
    except (ValueError, AuthorizationError) as error:
        QMessageBox.warning(parent, "Cannot Delete Selection", str(error))
    except SQLAlchemyError:
        QMessageBox.warning(parent, "Cannot Delete Selection", "Database error. Refresh the list and try again.")
    return False


def delete_drafts(parent, plans, ids):
    items = [(plans[key], f"#{key} · {plans[key].name} ({plans[key].academic_session})")
             for key in ids]
    return confirm_delete(parent, items, "Draft Routines")
