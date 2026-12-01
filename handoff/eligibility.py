from dataclasses import dataclass

from artwork.editions import read_edition
from bench.drafts import InspectionDraft
from remount.observations import PhysicalObservation
from remount.projection import project_group
from remount.registration import find_fit_for_source
from remount.review import review_fit


@dataclass(frozen=True, slots=True)
class EligibilityDecision:
    status: str
    target_edition: str
    target_groups: tuple[tuple[str, ...], ...]
    fit: str | None = None
    candidates: tuple[str, ...] = ()
    observations: tuple[PhysicalObservation, ...] = ()
    message: str = ''


def evaluate_eligibility(db, draft: InspectionDraft):
    fit = find_fit_for_source(db, draft.edition)
    if fit is None:
        return EligibilityDecision('eligible', draft.edition, (draft.seams,))
    review = review_fit(db, fit)
    source = read_edition(db, fit.source)
    target = read_edition(db, fit.target)
    outcomes = set()
    missing_landing = False
    for candidate in review.compatible:
        projection = project_group(source, target, draft.seams, candidate)
        if projection.target_group is None:
            missing_landing = True
        else:
            outcomes.add(projection.target_group)
    if not outcomes:
        status = 'refused'
        message = '所有整板解释均与实物发现冲突。' if review.conflict else '现有解释均缺少完整的目标接缝组。'
    elif len(outcomes) > 1 or missing_landing:
        status = 'pending'
        message = '现有解释的完整落点尚未确定。请补核实物标记后用原组续交。'
    else:
        status = 'eligible'
        message = ''
    return EligibilityDecision(
        status, fit.target, tuple(sorted(outcomes)), fit.id,
        tuple(candidate.name for candidate in review.compatible), review.observations, message,
    )
