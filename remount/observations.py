from dataclasses import dataclass

from artwork.editions import read_edition
from artwork.grid import occupied_cells
from remount.registration import read_fit
from workshop_db import MissingRecord, WorkshopError, number, number_id, write_transaction


class ObservationInputError(WorkshopError):
    pass


@dataclass(frozen=True, slots=True)
class PhysicalObservation:
    id: str
    fit: str
    marker: str
    source_cell: str
    target_cell: str


def append_observation(db, fit_number, marker, destination):
    with write_transaction(db):
        fit = read_fit(db, fit_number)
        if fit is None:
            raise MissingRecord('找不到改框记录。')
        source = read_edition(db, fit.source)
        target = read_edition(db, fit.target)
        markers = {cell.marker: cell.name for cell in occupied_cells(source).values() if cell.marker}
        if not isinstance(marker, str) or marker not in markers:
            raise ObservationInputError('该标记不属于改框的旧版。')
        if not isinstance(destination, str) or destination not in occupied_cells(target):
            raise ObservationInputError('发现位置须是新版有片格位。')
        key = db.execute(
            '''INSERT INTO observations (fit, marker, source_cell, target_cell)
               VALUES (?, ?, ?, ?)''',
            (number_id('F', fit_number), marker, markers[marker], destination),
        ).lastrowid
    return PhysicalObservation(number('O', key), fit_number, marker, markers[marker], destination)


def list_observations(db, fit):
    rows = db.execute('SELECT * FROM observations WHERE fit = ? ORDER BY id', (number_id('F', fit),))
    return tuple(
        PhysicalObservation(number('O', row['id']), fit, row['marker'], row['source_cell'], row['target_cell'])
        for row in rows
    )
