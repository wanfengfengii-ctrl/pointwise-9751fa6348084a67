import json
from dataclasses import asdict, dataclass

from artwork.grid import GridCell
from artwork.seams import Seam, generate_seams
from workshop_db import number, number_id, pack, write_transaction


@dataclass(frozen=True, slots=True)
class Edition:
    id: str
    board: str
    cells: tuple[GridCell, ...]
    seams: tuple[Seam, ...]


def publish_edition(db, draft):
    with write_transaction(db):
        key = db.execute(
            'INSERT INTO editions (board, cells) VALUES (?, ?)',
            (draft.board, pack([asdict(cell) for cell in draft.cells])),
        ).lastrowid
        edition = number('E', key)
        seams = generate_seams(edition, draft)
        db.executemany(
            '''INSERT INTO seams (id, edition, a_row, a_column, b_row, b_column)
               VALUES (?, ?, ?, ?, ?, ?)''',
            [(seam.id, key, *seam.endpoints[0], *seam.endpoints[1]) for seam in seams],
        )
    return Edition(edition, draft.board, draft.cells, seams)


def read_edition_seams(db, edition):
    rows = db.execute(
        'SELECT * FROM seams WHERE edition = ? ORDER BY id', (number_id('E', edition),)
    )
    return tuple(
        Seam(row['id'], edition, ((row['a_row'], row['a_column']), (row['b_row'], row['b_column'])))
        for row in rows
    )


def read_edition(db, edition):
    row = db.execute('SELECT * FROM editions WHERE id = ?', (number_id('E', edition),)).fetchone()
    if row is None:
        return None
    cells = tuple(GridCell(**spec) for spec in json.loads(row['cells']))
    return Edition(edition, row['board'], cells, read_edition_seams(db, edition))
