from dataclasses import dataclass

from artwork.editions import read_edition
from bench.drafts import InspectionDraft
from handoff.claims import read_claim, same_submission, save_claim_outcome, validate_claim_input
from handoff.eligibility import evaluate_eligibility
from handoff.evidence import freeze_evidence
from handoff.receipts import Receipt, insert_receipt, read_receipt
from workshop_db import Conflict, write_transaction


@dataclass(frozen=True, slots=True)
class SubmissionResult:
    status: str
    draft: InspectionDraft
    target_groups: tuple[tuple[str, ...], ...]
    receipt: Receipt | None = None
    message: str = ''


def submit_inspection(db, inspection, edition, members):
    with write_transaction(db):
        existing = read_claim(db, inspection)
        if existing is not None and existing.receipt is not None:
            if not same_submission(existing, edition, members):
                raise Conflict('该实核号已按另一组或校样签收。')
            receipt = read_receipt(db, existing.receipt)
            draft = InspectionDraft(inspection, existing.edition, existing.original_group)
            return SubmissionResult('signed', draft, (receipt.target_group,), receipt)
        draft = validate_claim_input(db, inspection, edition, members)
        decision = evaluate_eligibility(db, draft)
        if decision.status != 'eligible':
            save_claim_outcome(db, draft, decision.status, decision.target_groups, decision.message)
            return SubmissionResult(decision.status, draft, decision.target_groups, message=decision.message)
        board = read_edition(db, draft.edition).board
        receipt = insert_receipt(
            db, draft, board, decision.target_edition, decision.target_groups[0], freeze_evidence(decision),
        )
        save_claim_outcome(db, draft, 'signed', decision.target_groups, '', receipt.id)
        return SubmissionResult('signed', draft, decision.target_groups, receipt)
