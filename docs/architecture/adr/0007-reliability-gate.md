# ADR-0007: Evidence-structure reliability gate, calibrated per backend

Date: 2026-11-25 · Status: accepted (product uses it for the rule-based backend only)

## Context
FailTrace-Bench v0.4 showed that diagnoses were confidently wrong under distribution shift: healthy
incidents were diagnosed, missing evidence was ignored, and wrong answers were given before root
evidence arrived. Abstention thresholds tuned in-distribution did not transfer.

## Decision
- `app/calibration/reliability.py` estimates P(correct) with a logistic model over 11
  vocabulary-independent features:
  - the method's score and margin;
  - error, exception-carrying-error and symptom counts, and the symptom fraction;
  - warnings that carry exceptions;
  - whether the cited evidence includes an exception or only symptoms;
  - whether a CRITICAL event is present.

  Injection-suspected events are ignored.
- **Fitting** (`training/calibrate_model.py`) uses out-of-fold base predictions on train, with 5
  family-grouped folds. The threshold is chosen on validation as the highest coverage with selective
  risk ≤ 10%. Test data is never read.
- **Product:** after verification, a calibrated backend's diagnosis below threshold is *withheld*.
  It becomes an abstention: remediation, failure chain and verification steps are removed, and the
  ranked candidates stay visible for a human. The result carries the probability, threshold, model
  and calibration provenance, and the UI states it is lab-calibrated and not a guarantee.
  Uncalibrated backends are not gated.

## Measured consequences (v0.4 `test_ood`, scored once)
- **Rule backend:** selective accuracy 0.698 → 0.965, healthy abstention 0.80 → 1.00, incomplete
  abstention 0.71 → 0.97, premature wrong diagnoses at onset 0.22 → 0.00, AURC 0.127 → 0.063. Coverage
  fell 0.518 → 0.209, so it withholds many correct diagnoses too. Adopted for the product.
- **Learned backends:** the gate did **not** transfer. AURC worsened (0.128 → 0.245 and 0.130 →
  0.228), because their in-distribution out-of-fold errors (about 3%) taught it little about failure
  under shift. **Not adopted.** Next: train the gate with simulated shift (leave-one-format or
  leave-one-vocabulary-option out per fold).
- **Follow-up (2026-11-25), shift-aware calibration with exception-variant folds:** no candidate beat
  the existing gate or the models' own score on cross-fitted shifted data, so the learned backends'
  gates are unchanged and test was not re-scored. The train split can't simulate the held-out
  *wording* shift, because phrasing choices aren't recorded. See evaluation/results/README.md.
- **Update (2026-11-26), calibration system (dataset v0.6).** Gates are now selected and thresholded
  on a dedicated calibration-only system with its own vocabulary and exception variants.
  - **Rule backend:** the new gate is adopted in the product (threshold 0.667). On `test_ood`,
    coverage goes from 0.209 to 0.305 at risk 6.5%.
  - **LogReg:** its gate now works under shift (healthy abstention 0.10 → 0.86, premature diagnoses
    0.66 → 0.13), but its `test_ood` risk is 17%, above the target.
  - **HGBoost:** its gate is not adopted.

  Thresholds transfer only partially between shifted systems.
- **Calibration:** the probability is calibrated on lab data only, with no guarantee elsewhere. The
  10% risk target holds on lab test_ood for the rule backend (3.5%), but that is one environment
  family.
- **Update (2026-11-26), per-workspace risk target.** Each gate's parameters now carry *operating
  points* for the presets 5%, 10%, 20% and 30%. Each point records the threshold, coverage and
  selective risk, all measured with the same cross-fitted calibration-system probabilities that chose
  the default. The 10% point is the default threshold, unchanged; `calibrate_on_system.py --points`
  refuses to write if it can't reproduce that threshold.
  - Owners and admins pick a preset with `PATCH /workspaces/{id}/settings`. Members and viewers get
    403, and non-members get 404. Only presets are accepted, and every change is audited with its
    from/to values.
  - Each investigation records the target and threshold it used, so earlier results stay
    interpretable after a change.
  - A target without a calibrated point resolves to the nearest *stricter* point, never a looser one.
  - Rule gate on the calibration system: 5% answers 18.7% of incidents at 3.9% risk; 10% answers
    26.6% at 9.5%; 20% answers 35.5% at 20.0%; 30% answers 42.1% at 29.8%.

  These numbers come from calibration data and transfer only partially: at 10%, `test_ood` gave 30.5%
  coverage at 6.5% risk. The Settings page labels them as lab measurements, not guarantees. The
  non-default presets have **not** been scored on the test splits.
