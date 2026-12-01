from workshop_db import WorkshopError


class SelectionError(WorkshopError):
    pass


def normalize_selection(members):
    if not isinstance(members, (list, tuple)) or not members:
        raise SelectionError('请选择同次实核的至少一道接缝。')
    if any(not isinstance(member, str) or not member for member in members):
        raise SelectionError('接缝编号无效。')
    return tuple(sorted(set(members)))


def validate_edition_selection(edition, members):
    selection = normalize_selection(members)
    known = {seam.id for seam in edition.seams}
    if not set(selection) <= known:
        raise SelectionError('所选接缝须全部属于该校样。')
    return selection
