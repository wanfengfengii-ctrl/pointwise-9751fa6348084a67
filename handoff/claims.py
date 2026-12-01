import json
from dataclasses import dataclass

from artwork.editions import read_edition
from bench.drafts import resume_draft
from bench.selection import SelectionError, normalize_selection, validate_edition_selection
from workshop_db import Conflict, number, number_id, pack


@dataclass(frozen=True, slots=True)
class Claim:
    inspection: str
    edition: str
    original_group: tuple[str, ...]
    status: str
    target_groups: tuple[tuple[str, ...], ...]
    message: str
    receipt: str | None


def read_claim(db, inspection):
    row = db.execute('SELECT * FROM claims WHERE inspection = ?', (number_id('I', inspection),)).fetchone()
    if row is None:
        return None
    return Claim(
        inspection, number('E', row['source']), tuple(json.loads(row['original_group'])), row['status'],
        tuple(tuple(group) for group in json.loads(row['target_groups'])), row['message'],
        number('R', row['receipt']) if row['receipt'] is not None else None,
    )


def validate_claim_input(db, inspection, edition, members):
    draft = resume_draft(db, inspection)
    if draft.edition != edition:
        raise Conflict('提交的来源校样与原实核不同。')
    selection = validate_edition_selection(read_edition(db, edition), members)
    if draft.seams != selection:
        raise Conflict('提交组与原实核不同，请重新打开该笔实核。')
    return draft


def same_submission(claim, edition, members):
    try:
        return claim.edition == edition and claim.original_group == normalize_selection(members)
    except SelectionError:
        return False


def save_claim_outcome(db, draft, status, target_groups, message, receipt=None):
    db.execute(
        '''INSERT INTO claims (inspection, source, original_group, status, target_groups, message, receipt)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(inspection) DO UPDATE SET
             status = excluded.status, target_groups = excluded.target_groups,
             message = excluded.message, receipt = excluded.receipt''',
        (number_id('I', draft.id), number_id('E', draft.edition), pack(draft.seams), status,
         pack(target_groups), message, number_id('R', receipt)),
    )
