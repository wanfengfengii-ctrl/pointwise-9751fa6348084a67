from dataclasses import dataclass

from artwork.grid import occupied_cells


Coordinate = tuple[int, int]
Endpoints = tuple[Coordinate, Coordinate]


@dataclass(frozen=True, slots=True)
class Seam:
    id: str
    edition: str
    endpoints: Endpoints


def canonical_endpoints(first, second):
    first, second = tuple(first), tuple(second)
    return (first, second) if first <= second else (second, first)


def generate_seams(edition, grid):
    occupied = {cell.coordinate for cell in occupied_cells(grid).values()}
    seams = []
    for row, column in occupied:
        for neighbor in ((row + 1, column), (row, column + 1)):
            if neighbor in occupied:
                first, second = canonical_endpoints((row, column), neighbor)
                key = f'{edition}:{first[0]},{first[1]}~{second[0]},{second[1]}'
                seams.append(Seam(key, edition, (first, second)))
    return tuple(sorted(seams, key=lambda seam: seam.id))


def index_seams_by_endpoints(seams):
    return {seam.endpoints: seam for seam in seams}
