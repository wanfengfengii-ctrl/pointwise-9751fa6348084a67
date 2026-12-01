from dataclasses import dataclass

from collection.checklist import ChecklistEntry
from workshop_db import number, number_id


@dataclass(frozen=True, slots=True)
class ArchivedReport:
    id: str
    board: str
    receipts: tuple[str, ...]


def archive_report(db, board, entries: tuple[ChecklistEntry, ...]):
    key = db.execute('INSERT INTO reports (board) VALUES (?)', (board,)).lastrowid
    db.executemany(
        'INSERT INTO report_members (report, position, receipt) VALUES (?, ?, ?)',
        [(key, position, number_id('R', entry.receipt)) for position, entry in enumerate(entries)],
    )
    return ArchivedReport(number('C', key), board, tuple(entry.receipt for entry in entries))


def read_report(db, report):
    key = number_id('C', report)
    row = db.execute('SELECT board FROM reports WHERE id = ?', (key,)).fetchone()
    if row is None:
        return None
    members = db.execute('SELECT receipt FROM report_members WHERE report = ? ORDER BY position', (key,))
    return ArchivedReport(report, row['board'], tuple(number('R', item['receipt']) for item in members))


def list_board_reports(db, board):
    rows = db.execute('SELECT id FROM reports WHERE board = ? ORDER BY id', (board,))
    return tuple(number('C', row['id']) for row in rows)
