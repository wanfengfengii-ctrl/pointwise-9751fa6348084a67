import json
from dataclasses import asdict, dataclass

from artwork.editions import publish_edition
from artwork.grid import GridCell, GridDraft, GridInputError, parse_grid
from workshop_db import number, pack, write_transaction


@dataclass(frozen=True, slots=True)
class BoardRecord:
    board: str
    draft: GridDraft
    sample_key: str | None


def save_board_draft(db, board, cells, *, sample_key=None):
    draft = parse_grid(board, cells)
    with write_transaction(db):
        db.execute(
            '''INSERT INTO boards (board, draft, sample_key) VALUES (?, ?, ?)
               ON CONFLICT(board) DO UPDATE SET draft = excluded.draft''',
            (board, pack([asdict(cell) for cell in draft.cells]), sample_key),
        )
        return read_board(db, board)


def read_board(db, board):
    row = db.execute('SELECT * FROM boards WHERE board = ?', (board,)).fetchone()
    if row is None:
        return None
    cells = tuple(GridCell(**spec) for spec in json.loads(row['draft']))
    return BoardRecord(board, GridDraft(board, cells), row['sample_key'])


def list_boards(db):
    return tuple(row['board'] for row in db.execute('SELECT board FROM boards ORDER BY board'))


def list_board_editions(db, board):
    rows = db.execute('SELECT id FROM editions WHERE board = ? ORDER BY id', (board,))
    return tuple(number('E', row['id']) for row in rows)


def publish_board(db, board, cells=None):
    with write_transaction(db):
        record = read_board(db, board) if cells is None else save_board_draft(db, board, cells)
        if record is None:
            raise GridInputError('请先保存有效格图草稿。')
        return publish_edition(db, record.draft)
