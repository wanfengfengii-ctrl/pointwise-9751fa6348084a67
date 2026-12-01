import json
from dataclasses import dataclass

from bench.selection import SelectionError, validate_edition_selection
from workshop_db import Conflict, MissingRecord, number, number_id, pack, write_transaction


@dataclass(frozen=True, slots=True)
class InspectionDraft:
    id: str
    edition: str
    seams: tuple[str, ...]


def save_draft(db, edition, members, inspection=None):
    selection = validate_edition_selection(edition, members)
    with write_transaction(db):
        if inspection is None:
            key = db.execute(
                'INSERT INTO inspections (edition, members) VALUES (?, ?)',
                (number_id('E', edition.id), pack(selection)),
            ).lastrowid
            inspection = number('I', key)
        else:
            current = resume_draft(db, inspection)
            if current.edition != edition.id:
                raise SelectionError('此实核记录属于另一张校样。')
            key = number_id('I', inspection)
            if db.execute('SELECT 1 FROM claims WHERE inspection = ?', (key,)).fetchone():
                raise Conflict('已提交的实核组须按原组办理。')
            db.execute('UPDATE inspections SET members = ? WHERE id = ?', (pack(selection), key))
    return InspectionDraft(inspection, edition.id, selection)


def read_draft(db, inspection):
    row = db.execute('SELECT * FROM inspections WHERE id = ?', (number_id('I', inspection),)).fetchone()
    if row is None:
        return None
    return InspectionDraft(inspection, number('E', row['edition']), tuple(json.loads(row['members'])))


def resume_draft(db, inspection):
    draft = read_draft(db, inspection)
    if draft is None:
        raise MissingRecord('找不到这笔实核。')
    return draft
