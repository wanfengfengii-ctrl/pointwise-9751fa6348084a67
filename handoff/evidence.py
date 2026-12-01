import json
from dataclasses import asdict, dataclass

from handoff.eligibility import EligibilityDecision
from remount.observations import PhysicalObservation
from workshop_db import pack


@dataclass(frozen=True, slots=True)
class ReceiptEvidence:
    kind: str
    fit: str | None
    candidates: tuple[str, ...]
    observations: tuple[PhysicalObservation, ...]


def freeze_evidence(decision: EligibilityDecision):
    return ReceiptEvidence(
        'remount' if decision.fit else 'original', decision.fit, decision.candidates, decision.observations,
    )


def encode_evidence(evidence):
    return pack(asdict(evidence))


def decode_evidence(value):
    stored = json.loads(value)
    return ReceiptEvidence(
        stored['kind'], stored['fit'], tuple(stored['candidates']),
        tuple(PhysicalObservation(**item) for item in stored['observations']),
    )
