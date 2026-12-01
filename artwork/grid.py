from dataclasses import dataclass

from workshop_db import WorkshopError


class GridInputError(WorkshopError):
    pass


@dataclass(frozen=True, slots=True)
class GridCell:
    name: str
    row: int
    column: int
    tile: str | None
    marker: str | None = None

    @property
    def coordinate(self):
        return self.row, self.column


@dataclass(frozen=True, slots=True)
class GridDraft:
    board: str
    cells: tuple[GridCell, ...]


def is_label(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and value.isprintable()


def parse_grid(board, cells):
    if not is_label(board):
        raise GridInputError('请填写有效板号。')
    if not isinstance(cells, list) or not cells:
        raise GridInputError('格图须包含至少一个具名格位。')
    by_coordinate = {}
    names = set()
    markers = set()
    for spec in cells:
        if not isinstance(spec, dict) or not {'name', 'row', 'column', 'tile'} <= spec.keys():
            raise GridInputError('每格须填写名称、行、列及方片标签或 null。')
        name, row, column, tile = (spec[field] for field in ('name', 'row', 'column', 'tile'))
        marker = spec.get('marker')
        if not is_label(name) or name in names:
            raise GridInputError('格位名须有效且不重复。')
        if any(type(axis) is not int or not -(2**63) <= axis < 2**63 for axis in (row, column)):
            raise GridInputError('行列须为 SQLite 可存储的整数。')
        if (row, column) in by_coordinate:
            raise GridInputError('格位坐标重复。')
        if tile is not None and not is_label(tile):
            raise GridInputError('方片标签须为非空文字。')
        if marker is not None:
            if tile is None or not is_label(marker) or marker in markers:
                raise GridInputError('实物标记只用于有片格位且在图版内唯一。')
            markers.add(marker)
        names.add(name)
        by_coordinate[row, column] = GridCell(name, row, column, tile, marker)
    return GridDraft(board, tuple(by_coordinate[point] for point in sorted(by_coordinate)))


def occupied_cells(grid):
    return {cell.name: cell for cell in grid.cells if cell.tile is not None}
