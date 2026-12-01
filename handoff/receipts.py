import json
from dataclasses import dataclass

from handoff.evidence import ReceiptEvidence, decode_evidence, encode_evidence
from workshop_db import number, number_id, pack


@dataclass(frozen=True, slots=True)
class Receipt:
    id: str
    inspection: str
    board: str
    source_edition: str
    original_group: tuple[str, ...]
    target_edition: str
    target_group: tuple[str, ...]
    evidence: ReceiptEvidence


def insert_receipt(db, draft, board, target_edition, target_group, evidence):
    key = db.execute(
        '''INSERT INTO receipts (inspection, board, source, target, original_group, target_group, evidence)
           VALUES (?, ?, ?, ?, ?, ?, ?)''',
        (number_id('I', draft.id), board, number_id('E', draft.edition), number_id('E', target_edition),
         pack(draft.seams), pack(target_group), encode_evidence(evidence)),
    ).lastrowid
    return Receipt(number('R', key), draft.id, board, draft.edition, draft.seams, target_edition, target_group, evidence)


def _decode(row):
    return Receipt(
        number('R', row['id']), number('I', row['inspection']), row['board'],
        number('E', row['source']), tuple(json.loads(row['original_group'])),
        number('E', row['target']), tuple(json.loads(row['target_group'])), decode_evidence(row['evidence']),
    )


def read_receipt(db, receipt):
    row = db.execute('SELECT * FROM receipts WHERE id = ?', (number_id('R', receipt),)).fetchone()
    return _decode(row) if row is not None else None


def list_board_receipts(db, board):
    rows = db.execute('SELECT * FROM receipts WHERE board = ? ORDER BY id', (board,))
    return tuple(_decode(row) for row in rows)
