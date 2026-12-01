from dataclasses import dataclass

from collection.archive import read_report
from handoff.receipts import Receipt, read_receipt
from workshop_db import MissingRecord


@dataclass(frozen=True, slots=True)
class CollectionResult:
    kind: str
    number: str
    board: str
    receipts: tuple[Receipt, ...]


def collect_by_number(db, identifier):
    receipt = read_receipt(db, identifier)
    if receipt is not None:
        return CollectionResult('receipt', identifier, receipt.board, (receipt,))
    report = read_report(db, identifier)
    if report is None:
        raise MissingRecord('找不到该签收号或交件号。')
    receipts = tuple(read_receipt(db, key) for key in report.receipts)
    return CollectionResult('report', identifier, report.board, receipts)
