"""Leakage-resistant splits.

* Holdout systems go entirely to ``test_ood`` (system-level holdout, FT-OOD).
* Every other record is assigned by *family*, stratified by (subset, root-cause category) of the
  family's original (non-derived) records. Large families (>= LARGE_FAMILY) are placed first, then
  the rest in seeded random order, each into the split with the largest relative shortfall against
  its ~70/15/15 *incident* target. Near-duplicate families stay whole without skewing split sizes.
  Derived incomplete variants follow their base family.
  A family never spans two splits.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Sequence

from ftdataset.schema import IncidentRecord

RATIOS = {"train": 0.70, "validation": 0.15, "test": 0.15}
LARGE_FAMILY = 3


def assign_splits(records: Sequence[IncidentRecord], holdout_systems: set[str], seed: int = 1234,
                  calibration_systems: frozenset[str] | set[str] = frozenset()) -> None:
    """Calibration systems go entirely to ``calibration`` and, like holdout systems, are excluded from
    the stratified shuffle, so adding them never changes the other splits."""
    rng = random.Random(seed)
    family_size: dict[str, int] = defaultdict(int)
    family_key: dict[str, tuple[str, str]] = {}
    for r in sorted(records, key=lambda r: r.incident_id):
        if r.system in holdout_systems or r.system in calibration_systems:
            continue
        family_size[r.family_id] += 1
        if r.derived_from is None:
            family_key.setdefault(r.family_id, (r.subset, r.root_cause_category))
    families_by_key: dict[tuple[str, str], list[str]] = defaultdict(list)
    for fam, key in family_key.items():
        families_by_key[key].append(fam)

    family_split: dict[str, str] = {}
    for key in sorted(families_by_key):
        fams = sorted(families_by_key[key])
        rng.shuffle(fams)
        # Large near-duplicate families are packed first; all others follow in seeded random order so that
        # small families with different compositions (e.g. base + incomplete variant) spread over splits.
        fams.sort(key=lambda f: -family_size[f] if family_size[f] >= LARGE_FAMILY else 0)
        total = sum(family_size[f] for f in fams)
        filled = dict.fromkeys(RATIOS, 0)
        for fam in fams:
            # split with the largest *relative* shortfall against its target
            target = max(RATIOS, key=lambda s: ((RATIOS[s] * total - filled[s]) / (RATIOS[s] * total),
                                                -list(RATIOS).index(s)))
            family_split[fam] = target
            filled[target] += family_size[fam]

    for r in records:
        if r.system in holdout_systems:
            r.split = "test_ood"
        elif r.system in calibration_systems:
            r.split = "calibration"
        else:
            r.split = family_split[r.family_id]  # type: ignore[assignment]
