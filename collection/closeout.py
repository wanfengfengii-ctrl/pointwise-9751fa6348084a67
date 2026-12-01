from artwork.catalog import read_board
from collection.archive import archive_report
from collection.checklist import build_checklist
from workshop_db import WorkshopError, write_transaction


class CloseoutError(WorkshopError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def close_board(db, board):
    with write_transaction(db):
        if read_board(db, board) is None:
            raise CloseoutError(404, '找不到待交拼板。')
        entries = build_checklist(db, board)
        if not entries:
            raise CloseoutError(409, '该板尚无正式签收可结清。')
        return archive_report(db, board, entries)
