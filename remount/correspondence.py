from dataclasses import dataclass

from artwork.grid import is_label, occupied_cells
from workshop_db import WorkshopError


class FitInputError(WorkshopError):
    pass


@dataclass(frozen=True, slots=True)
class BoardCorrespondence:
    name: str
    mapping: dict[str, str]


def validate_correspondences(source, target, candidates):
    if not isinstance(candidates, list) or not candidates:
        raise FitInputError('改框须登记至少一项具名整板对应。')
    old_cells = set(occupied_cells(source))
    new_cells = set(occupied_cells(target))
    if len(old_cells) != len(new_cells):
        raise FitInputError('两版占用格位数须相同。')
    by_name = {}
    for spec in candidates:
        if not isinstance(spec, dict):
            raise FitInputError('候选须含名称和整板格位映射。')
        name, mapping = spec.get('name'), spec.get('mapping')
        if not is_label(name) or name in by_name:
            raise FitInputError('候选名须有效且不重复。')
        if not isinstance(mapping, dict) or set(mapping) != old_cells:
            raise FitInputError('候选须覆盖且仅覆盖旧版占用格位。')
        if any(not isinstance(value, str) for value in mapping.values()) or set(mapping.values()) != new_cells:
            raise FitInputError('候选须一对一覆盖新版占用格位。')
        by_name[name] = BoardCorrespondence(name, dict(sorted(mapping.items())))
    return tuple(by_name[name] for name in sorted(by_name))


def destination_for_cell(correspondence, source_cell):
    return correspondence.mapping[source_cell]
