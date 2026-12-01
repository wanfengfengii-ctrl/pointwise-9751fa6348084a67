from dataclasses import dataclass

from remount.correspondence import BoardCorrespondence, destination_for_cell
from remount.observations import PhysicalObservation, list_observations
from remount.registration import RemountFit


@dataclass(frozen=True, slots=True)
class FitReview:
    fit: RemountFit
    compatible: tuple[BoardCorrespondence, ...]
    observations: tuple[PhysicalObservation, ...]
    conflict: bool


def compatible_correspondences(candidates, observations):
    return tuple(
        candidate for candidate in candidates
        if all(destination_for_cell(candidate, item.source_cell) == item.target_cell for item in observations)
    )


def review_fit(db, fit):
    observations = list_observations(db, fit.id)
    compatible = compatible_correspondences(fit.candidates, observations)
    return FitReview(fit, compatible, observations, not compatible)
