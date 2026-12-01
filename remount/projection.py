from dataclasses import dataclass

from artwork.grid import occupied_cells
from artwork.seams import canonical_endpoints, index_seams_by_endpoints
from remount.correspondence import destination_for_cell


@dataclass(frozen=True, slots=True)
class GroupProjection:
    candidate: str
    target_group: tuple[str, ...] | None


def project_group(source, target, members, correspondence):
    source_endpoints = {seam.id: seam.endpoints for seam in source.seams}
    old_names = {cell.coordinate: cell.name for cell in occupied_cells(source).values()}
    new_cells = occupied_cells(target)
    new_seams = index_seams_by_endpoints(target.seams)
    mapped = set()
    for member in members:
        first, second = source_endpoints[member]
        first_name = destination_for_cell(correspondence, old_names[first])
        second_name = destination_for_cell(correspondence, old_names[second])
        endpoints = canonical_endpoints(new_cells[first_name].coordinate, new_cells[second_name].coordinate)
        landing = new_seams.get(endpoints)
        if landing is None:
            return GroupProjection(correspondence.name, None)
        mapped.add(landing.id)
    return GroupProjection(correspondence.name, tuple(sorted(mapped)))
