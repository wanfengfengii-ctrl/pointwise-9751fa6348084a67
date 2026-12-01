import json
from dataclasses import asdict, dataclass

from artwork.editions import read_edition
from remount.correspondence import BoardCorrespondence, validate_correspondences
from remount.correspondence import FitInputError as FitInputError
from workshop_db import number, number_id, pack, write_transaction


@dataclass(frozen=True, slots=True)
class RemountFit:
    id: str
    source: str
    target: str
    candidates: tuple[BoardCorrespondence, ...]


def register_fit(db, source, target, candidates):
    old = read_edition(db, source)
    new = read_edition(db, target)
    if old is None or new is None or old.board != new.board or source == target:
        raise FitInputError('改框须引用同板的两个不同固定版。')
    validated = validate_correspondences(old, new, candidates)
    source_key, target_key = number_id('E', source), number_id('E', target)
    with write_transaction(db):
        used = db.execute(
            'SELECT 1 FROM fits WHERE source IN (?, ?) OR target IN (?, ?)',
            (source_key, target_key, source_key, target_key),
        ).fetchone()
        if used:
            raise FitInputError('一张固定版只能参加一次改框。')
        key = db.execute(
            'INSERT INTO fits (source, target, candidates) VALUES (?, ?, ?)',
            (source_key, target_key, pack([asdict(item) for item in validated])),
        ).lastrowid
    return RemountFit(number('F', key), source, target, validated)


def _decode(row):
    if row is None:
        return None
    return RemountFit(
        number('F', row['id']), number('E', row['source']), number('E', row['target']),
        tuple(BoardCorrespondence(**item) for item in json.loads(row['candidates'])),
    )


def read_fit(db, fit):
    row = db.execute('SELECT * FROM fits WHERE id = ?', (number_id('F', fit),)).fetchone()
    return _decode(row)


def find_fit_for_source(db, edition):
    row = db.execute('SELECT * FROM fits WHERE source = ?', (number_id('E', edition),)).fetchone()
    return _decode(row)
