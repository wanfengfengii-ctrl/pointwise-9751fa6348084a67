from dataclasses import dataclass

from handoff.receipts import list_board_receipts


@dataclass(frozen=True, slots=True)
class ChecklistEntry:
    receipt: str
    inspection: str
    original_group: tuple[str, ...]
    target_edition: str
    target_group: tuple[str, ...]


def build_checklist(db, board):
    return tuple(
        ChecklistEntry(receipt.id, receipt.inspection, receipt.original_group, receipt.target_edition, receipt.target_group)
        for receipt in list_board_receipts(db, board)
    )
