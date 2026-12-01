from dataclasses import dataclass

from artwork.editions import Edition, read_edition
from bench.drafts import InspectionDraft, resume_draft, save_draft
from bench.selection import SelectionError
from workshop_db import MissingRecord


@dataclass(frozen=True, slots=True)
class WorksheetView:
    edition: Edition
    draft: InspectionDraft | None = None
    status: str = 'worksheet'
    target_groups: tuple[tuple[str, ...], ...] = ()
    message: str = ''


def open_worksheet(db, edition, inspection=None):
    fixed = read_edition(db, edition)
    if fixed is None:
        raise MissingRecord('找不到该校样。')
    if inspection is None:
        return WorksheetView(fixed)
    draft = resume_draft(db, inspection)
    if draft.edition != edition:
        raise SelectionError('此实核记录属于另一张校样。')
    return WorksheetView(fixed, draft)


def preview_inspection(db, edition, members, inspection=None):
    view = open_worksheet(db, edition)
    draft = save_draft(db, view.edition, members, inspection)
    return WorksheetView(view.edition, draft, 'preview')


def build_continuation_view(db, draft, status, target_groups=(), message=''):
    view = open_worksheet(db, draft.edition)
    return WorksheetView(view.edition, draft, status, target_groups, message)
