# Evaluation results

Every number here was measured by `evaluation/evaluate_rca.py` on the dataset named by its
fingerprint. Nothing is estimated or copied from elsewhere. Newest first.

## Instrumentation recommendations for blind faults (roadmap 2.5), failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-12-27

Artifact: `recommendations_1a7f3d9783a8971f.json`, from `evaluation/recommend_instrumentation.py`. It holds the code, where
to put it and its limit. The code is in `failure_lab/instrumentation.py`; the lab runs exactly what is recommended.

A cause gets a recommendation when none of the nine measured artifacts shows its fault in at least 10% of its **train**
incidents. Three causes qualify. Cells are counts of incidents.

| Cause | Template | Blind in train | Blind before → after: test | test_ood | calibration | Fires in healthy incidents (test / test_ood / calibration) | Fires for other causes |
|---|---|---|---|---|---|---|---|
| memory exhaustion | count refused allocations | 69 of 69 | 17 → 0 of 17 | 50 → 0 of 50 | 50 → 0 of 50 | 0 of 15 / 0 of 50 / 0 of 50 | none |
| network failure | count connections dropped by a peer | 39 of 70 | 12 → 0 of 16 | 50 → 0 of 50 | 50 → 0 of 50 | **3 of 15 / 13 of 50 / 16 of 50** | **45 of 152 / 134 of 500 / 133 of 500** |
| dependency incompatibility | check required library names at startup | 32 of 71 | 6 → 0 of 15 | 0 of 50 (not blind) | 50 → 0 of 50 | 0 of 15 / 0 of 50 / 0 of 50 | none |

**What this shows:**
- **The zeros after are expected, not a discovery.** The templates were written knowing the lab's faults. They show that
  the code works through real library wrappers, not that it covers faults outside the lab.
- **A raw peer-drop counter is not enough.** It also fires in 20-32% of healthy incidents and 27-30% of incidents with
  another cause, because harmless resets are common. That rate is set by how often the lab adds harmless errors, so it is
  not a production estimate. The template says to compare with the usual rate and to leave out inbound connections;
  neither was tested.
- Running on real libraries found a bug: pydantic raises its own error for a removed name, which crashed the first
  version of the startup check.

**Limits:** this measures visibility, not diagnosis: no diagnoser was run, and Phase 1 showed that a clearer line can leave
accuracy unchanged. The memory template sees only a Python `MemoryError`; a process killed by the kernel or container
runtime never runs it. The API check covers only the names it is given; here it was given the name that failed.

## Removing evidence: withdraw or invent? (roadmap 2.4), failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-12-26

Artifact: `removal_1a7f3d9783a8971f.json`, from `evaluation/evaluate_removal.py`. A second full run gave identical rows.

RCSI checks that an answer survives harmless changes. This checks the opposite: after evidence is deleted,
a diagnosis may be kept (while root-cause lines remain) or withdrawn, but must not become a *different* cause.
The removals (`app.rcsi.transforms.REMOVALS`) are kept out of the RCSI score. Single-fault incidents only: 168
in test, 550 in test_ood. Root-cause line labels are used for scoring only. CIs resample the 11 causes.

**test_ood (unseen system):**

| Removal | Diagnoser | Kept while root evidence is left | Still answers with no root evidence left | Switched to a different cause |
|---|---|---|---|---|
| 25% of warnings, errors, exceptions | rule + gate | 0.92 | **0.00** (n=112) | **0.00** |
| | TF-IDF | 0.88 | 0.98 [0.96, 1.00] | 0.23 [0.20, 0.27] |
| | SVD | 0.82 | 0.71 [0.61, 0.83] | 0.22 [0.19, 0.25] |
| 50% | rule + gate | 0.79 | **0.00** (n=215) | **0.00** |
| | TF-IDF | 0.82 | 0.86 [0.80, 0.91] | 0.34 [0.28, 0.40] |
| | SVD | 0.74 | 0.67 [0.62, 0.75] | 0.33 [0.29, 0.37] |
| 100% | rule + gate | n/a | **0.00** (n=520) | **0.00** |
| | TF-IDF | 0.00 (n=30) | 0.20 [0.10, 0.30] | 0.20 [0.10, 0.29] |
| | SVD | 0.00 (n=30) | 0.14 [0.06, 0.23] | 0.14 [0.05, 0.24] |
| Exception class, text and traceback only | rule + gate | 0.00 | n/a | **0.00** |
| | TF-IDF | 0.43 | n/a | 0.57 [0.37, 0.76] |
| | SVD | 0.29 | n/a | 0.66 [0.47, 0.83] |
| Exactly the cited events | rule + gate | 0.00 | **0.00** (n=122) | **0.00** |
| | TF-IDF | 0.11 | 0.95 [0.87, 0.99] | 0.93 [0.87, 0.97] |

"Switched" is a share of the originally answered incidents: 200 for the rules, 550 for TF-IDF, 539 for SVD. The 75%
level and the test split are in the artifact.

**What this shows:**
- **On the unseen system the learned models invent a new cause instead of withdrawing.** Losing a random quarter
  of the evidence changes the cause in 22-23% of answers. These switches are mostly harmful: for TF-IDF at 25%, 89
  of 126 left a right answer and 15 reached one. Answers given with no root evidence left are right in 17 of 112.
- **The failure does not show on seen systems.** On test, both models switch in about 1% of answers or fewer when events are
  removed (6-7% when exception details are cut) and withdraw almost always once root evidence is gone. They were
  trained on missing-evidence incidents and learned that skill for the seen wording only.
- **The gated rule baseline behaves as wanted, at a price.** It never switches on test_ood, but it answers only 200 of
  550 incidents there. On test it switched 8 of 101 answers when exception details were cut.
- Its citations are necessary: removing exactly the cited events ended every rule answer. TF-IDF cites its
  top three weighted events, and removing them usually moves it to another cause (often `db_connection_refused`).

**Limits:** the learned models are ungated, so this measures the models and not a gated product setup. "No root
evidence" follows the lab's line roles; effects that remain can hint at the cause. FailTrace-SLM was not run (about 7
more inferences per incident). The product doesn't run these removals yet.

## MED on measured evidence (roadmap 2.1-2.3), failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-12-26

Artifacts: `evidence_registry_1a7f3d9783a8971f.json` (`evaluation/evidence_registry.py`) and
`med_measured_1a7f3d9783a8971f.json` (`evaluation/evaluate_med_measured.py`).

**What is new.** MED assumed that an artifact shows a fault with probability 0.9 if the scenario design
says so, else 0.1, and the older simulation below answered requests from that same design table. Now nine
artifacts are collected by real probes while the real fault is live (`failure_lab/probes.py`). MED is
refitted on train incidents only, and each held-out request is answered with what the probe showed on that
incident. test_ood and calibration use fault variants absent from train, except pool exhaustion, port
conflicts and memory exhaustion, which have a single variant. All regenerated logs equal the stored dataset byte for byte.

**Not measured:** `container_restart_history`, `database_server_logs`, `memory_usage`, `upstream_logs`. The
lab has no containers, database server or upstream logs, and its memory fault allocates nothing.

**Registry: where measurement and design disagree** (train, Windows host):

| Cause | Design says | Measured share of incidents where the artifact shows a fault |
|---|---|---|
| db_connection_refused | ports, restarts, server logs | ports, network, migrations, traces: all 1.00 |
| db_pool_exhaustion | connection metrics, pool settings | those two, plus migrations and traces: all 1.00 |
| dns_resolution_failure | network, configuration | network 1.00, configuration **0.00** (the hostname is well-formed) |
| dependency_incompatibility | versions | 0.55 (an installed but incompatible package looks normal in a list) |
| network_failure | network, upstream logs | network 0.44, traces 0.44 (a TCP check still connects when the peer resets) |
| memory_exhaustion | memory usage | nothing measurable shows it |

**Simulated requests**, budget 3, start: rule baseline (hidden cause on top in 0% of incidents). Share
with the right top cause, and the difference to the shipped policy with a 95% CI that resamples the
11 causes:

| Policy | test (31) | test_ood (110) | calibration (110) | Mean cost, test_ood |
|---|---|---|---|---|
| Shipped MED (assumed table) | 0.161 | 0.109 | 0.118 | 0.358 |
| Shipped choice, answers read with measured table | 0.355 | 0.364, [+0.000, +0.545] | 0.209, [-0.182, +0.455] | 0.358 |
| MED, measured table | 0.484 | 0.364, [-0.018, +0.545] | 0.364, [+0.000, +0.518] | 0.368 |
| Information gain only (adaptive CMI), measured | 0.484 | 0.455, [-0.018, +0.709] | 0.455, [+0.091, +0.609] improved | 0.622 |
| Greedy on expected top belief, measured | 0.387 | 0.455, [+0.091, +0.618] improved | 0.455, [+0.091, +0.600] improved | 0.656 |
| Fixed CMI order, measured | 0.419 | 0.364, [-0.091, +0.600] | 0.327, [-0.118, +0.518] | 0.885 |
| FailTrace-SLM's missing list | 0.387 | 0.318, [-0.155, +0.573] | not run | 0.370 |
| Cheapest-first checklist | 0.290 | 0.273, [-0.200, +0.527] | 0.182, [-0.236, +0.400] | 0.300 |
| Random (20 seeds) | 0.353 | 0.300 | 0.261 | 0.604 |

**What this shows:**
- **The shipped table misreads real evidence.** Shipped MED scores below random requests on all three splits, but
  random's answers are read with the measured table. Read the same way, the shipped choices are level with random
  (0.355 / 0.364 / 0.209 against 0.353 / 0.300 / 0.261).
- **The measured table scores higher on every split, but most of the gain is not established.** Probe results are
  nearly identical within a cause, so this is a sample of 11 causes, not 110 incidents. Resampling incidents
  instead would have called most differences on the unseen systems improvements. The CIs are not corrected for
  comparing several policies.
- On test_ood the cost-weighted refit gains nothing from *choosing* better: asking the shipped questions and
  reading the answers with the measured table scores the same (0.364). On calibration choosing helps too.
- Cost weighting still trades accuracy for cheaper requests (0.364 against 0.455 on both unseen systems).
- **There is a ceiling.** On 18% (test_ood) and 27% (calibration) of incidents no measured artifact shows the
  fault, mostly peer resets, API incompatibilities and memory. Better selection can't fix that.

**Limits:** the probes and the faults come from the same lab; what counts as "shows a fault" is a rule in each probe;
all exhausted lab pools use max_overflow=0, which makes `pool_configuration` look perfect; a closed port times
out on Windows but refuses at once on Linux, so trace rates would differ there. **The product still uses the
assumed table**, and these numbers are not comparable to the older simulation below (other artifacts, other responder).

## Why retrained SVD still regresses on test_ood (roadmap 1.3f), failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-12-08

Artifact: `svd_regression_1a7f3d9783a8971f.json`, from `evaluation/svd_regression.py`. Fitting uses
train / validation only; scoring uses the 500 unchanged test_ood incidents of the other causes. The
retrained arm uses `config_validation_reworded`. Seed 1234 reproduces the stored 1.3e number
(0.674 → 0.644).

| Seed | Before | After | Paired 95% CI | After, original threshold | After, original hyperparameters | Frozen basis | Frozen basis CI | Target pair: after / frozen basis |
|---|---|---|---|---|---|---|---|---|
| 1234 | 0.674 | 0.644 | [-0.056, -0.004] degraded | 0.642 | 0.630 | 0.662 | [-0.028, +0.002] inconclusive | 0.95 / 0.50 |
| 1 | 0.666 | 0.628 | [-0.064, -0.010] degraded | 0.628 | 0.650 | 0.640 | [-0.044, -0.010] degraded | 0.98 / 0.49 |
| 2 | 0.664 | 0.640 | [-0.054, +0.004] inconclusive | 0.652 | 0.628 | 0.658 | [-0.024, +0.012] inconclusive | 0.95 / 0.50 |
| 3 | 0.668 | 0.626 | [-0.066, -0.018] degraded | 0.644 | 0.634 | 0.658 | [-0.022, +0.000] inconclusive | 0.94 / 0.50 |
| 4 | 0.660 | 0.646 | [-0.040, +0.010] inconclusive | 0.646 | same grid choice | 0.652 | [-0.026, +0.008] inconclusive | 0.96 / 0.49 |

*Frozen basis*: the original model's TF-IDF vocabulary and SVD basis are kept; only the boosting model
(same hyperparameters) and its threshold are refitted on the instrumented data.

**What this shows:**
- **Not refit noise:** the change is negative on all 5 seeds (-0.014 to -0.042); 3 CIs exclude 0.
- **Not the abstain threshold or the grid choice:** giving the retrained model the original threshold
  or the original hyperparameters leaves it below the original model on every seed but one (seed 1,
  original hyperparameters: 0.650 vs 0.666).
- **Not one shortcut:** unlike 1.3d, the losses are spread across categories (seed 1234: request_timeout
  0.34 → 0.24, memory_exhaustion 0.82 → 0.74, dns_resolution_failure 1.00 → 0.94), and most moved answers
  go to *abstain* or between non-target causes. The largest single move is 13 dependency incidents
  going from a wrong `db_connection_refused` to abstain, which costs nothing.
- **The refitted basis explains most of it, and the benefit with it.** With the basis frozen, the mean
  drop shrinks from -0.030 to -0.012 (4 of 5 CIs include 0). But the frozen model no longer fixes the
  target pair (0.50, the same as before instrumentation): `setting` and `validator` are not in the old
  vocabulary, so the frozen basis cannot see the new line. For this model, the gain and most of the
  loss come from the same step, re-learning the representation. A small residual drop (-0.01, one
  degraded CI) remains from refitting the boosting model alone.
- TF-IDF + logistic regression, with no shared low-rank basis, got the gain without the loss (1.3e).
- For practice: retraining a low-rank model after an instrumentation change can cost a few points on
  unseen systems even with a wording that passes the overlap rule, so the cross-category regression
  check has to stay part of every instrumentation verification.

## Reworded settings check, chosen on train only (roadmap 1.3e), failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-12-08

Artifacts: `instrumentation_config_validation_reworded_1a7f3d9783a8971f.json` (new wording) and
`instrumentation_config_validation_1a7f3d9783a8971f.json` (old wording, re-run so it is also scored on
the calibration split). Command: `evaluation/instrumentation_experiment.py --profile <profile> [--retrain]`.

**Wording rule (train / validation only):** no word of the line's prefix may occur in any train /
validation incident of another cause (`prefix_overlap`, stored in the artifact). The old prefix
`settings check failed` fails it (`failed` in 1,028 incidents, `check` in 206, `settings` in 9). The
new prefix `setting validator` passes (0, 0). Only the prefix differs between the two profiles.

**Held-out check:** the `calibration` split (catalog-svc, its own formats and vocabulary). It was
never used to fit these models, to choose the wording, or in 1.3d. It *was* used earlier to fit
reliability gates; the numbers below are ungated. test_ood is reported too, but it is not a clean check
of the rule: the rule was written after 1.3d found the problem there.

Retrained TF-IDF / SVD, accuracy on the two target causes and the paired 95% CI on the *other*
categories (inputs unchanged, only the model differs):

| Method | Split | Old wording: targets | Old: other categories | New wording: targets | New: other categories |
|---|---|---|---|---|---|
| tfidf-logreg | test_ood | 0.47 → 0.99 | 0.716 → 0.642, [-0.098, -0.050] degraded | 0.47 → 0.98 | 0.716 → 0.712, [-0.012, +0.004] inconclusive |
| tfidf-logreg | calibration | 0.45 → 0.99 | 0.744 → 0.756, [+0.004, +0.022] improved | 0.45 → 0.99 | 0.744 → 0.756, [+0.004, +0.022] improved |
| svd-hgboost | test_ood | 0.50 → 0.98 | 0.674 → 0.644, [-0.056, -0.002] degraded | 0.50 → 0.95 | 0.674 → 0.644, [-0.056, -0.004] degraded |
| svd-hgboost | calibration | 0.33 → 0.73 | 0.638 → 0.610, [-0.060, +0.002] inconclusive | 0.33 → 0.69 | 0.638 → 0.630, [-0.036, +0.022] inconclusive |

Without retraining, the new wording changes no target accuracy on test or test_ood (same as the old).
On calibration, the rule baseline goes 0.00 → 0.50 with either wording; it does not learn, so the
check line's own message is what it reads. Test (seen systems) numbers are in the artifacts.

**What this shows:**
- The train-only rule removes TF-IDF's test_ood regression, which supports the 1.3d explanation.
- On the clean held-out system the two wordings are indistinguishable. That system has no phrase
  like "check failed" in other causes, so it cannot test the rule; it only shows that the new
  wording does no harm there.
- **Negative result:** SVD's test_ood regression is unchanged with the new wording, so for SVD the
  wording is not the cause. Its cause is not identified yet.
- FailTrace-SLM was not re-scored with the new wording (the old file still holds its 1.3 run, test and
  test_ood only).

## Diagnostic coverage per category, failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-12-08

**Method:** `evaluation/diagnostic_coverage.py` → `coverage_1a7f3d9783a8971f.json` (the manifest lists every
source file with its SHA-256). Same ungated result files as the collision report. Standard incidents.
Status from the 95% Wilson interval of accuracy: **covered** if the lower bound ≥ 0.80, **blind spot** if
the upper bound < 0.50, else **partial**. With ~14 incidents per category on test, even 14/14 correct is
only "partial".

Categories (of 12, healthy included) per status, covered / partial / blind spot:

| Diagnoser | test (seen systems) | test_ood (unseen system) |
|---|---|---|
| rule v0.2 | 2 / 4 / 6 | 5 / 0 / 7 |
| TF-IDF LR | 4 / 8 / 0 | 7 / 2 / 3 |
| SVD-HGB | 3 / 9 / 0 | 5 / 3 / 4 |
| FailTrace-SLM v0.1 | 4 / 8 / 0 | 8 / 2 / 2 |

Blind spots on test_ood (accuracy, most frequent wrong answer):
- rule v0.2: 7 categories, all at 0.00 with no wrong answer. It abstains on causes its rules don't
  recognise in the unseen phrasing.
- TF-IDF LR: healthy (0.10, → DB connection refused), DB connection refused (0.06, → DB migration),
  missing env var (0.00, → invalid configuration).
- SVD-HGB: DB connection refused (0.14), dependency incompatibility (0.06), missing env var (0.00),
  request timeout (0.34).
- FailTrace-SLM: DNS failure (0.12, → network failure), missing env var (0.00, → invalid configuration).

**Reading:**
- No diagnoser covers every category on the unseen system, and their blind spots differ.
- *Missing env var* is a blind spot for three of the four, but the rule baseline gets all 50 right.
- No category is a blind spot for every diagnoser. On test_ood every category has some diagnoser
  rated covered, except DB connection refused (best 0.76, partial).
- Choosing the right diagnoser per category would need labels at diagnosis time, so this is not a
  claim that an ensemble would work.

## Full settings check: where the regression comes from (roadmap 1.3d), failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-12-08

**Method:** `evaluation/instrumentation_experiment.py --profile full_config_validation [--retrain]` →
`instrumentation_full_config_validation_1a7f3d9783a8971f.json`. The settings check now also reports config
files it could not parse, so *every* env-var / config failure gets one check line. Protocol as in 1.3c.

| Diagnoser | test_ood target accuracy | test_ood other categories (n=500) |
|---|---|---|
| TF-IDF LR, frozen | 0.47 → 0.50 (CI +0.00, +0.07) | unchanged inputs |
| TF-IDF LR, retrained | 0.47 → **1.00** | **0.72 → 0.65** |
| SVD-HGB, retrained | 0.50 → **0.96** | **0.67 → 0.65** |

On test (seen systems) both retrained models reach 1.00 on the target and keep the other categories
(1.00 → 1.00, 0.97 → 0.98).

**Result:** covering parse errors did not remove the regression, so the "no check line means config" shortcut
from 1.3c was not the main cause.

**Cause, measured:** the unseen system's dependency errors read `dependency check failed: …`. The phrase
"check failed" appears in all 50 test_ood dependency incidents, never in a training dependency incident
(only in 35 training DB-connection incidents). The instrumentation line starts `settings check failed: …`,
so the bag-of-words models learn "check failed" → configuration. 30 of the 50 dependency incidents
move to invalid configuration.

**Reading:** the wording of an instrumentation message can collide with phrasing in systems the diagnoser
has never seen. Rewording the line now would be tuned on test data, so it was not done. A reworded or
structured line (e.g. a distinct event name) has to be chosen without looking at test_ood and checked on
a new held-out system.

## Instrumentation + retraining (roadmap 1.3c), failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-12-08

**Method:** `evaluation/instrumentation_experiment.py --retrain` → same result file, entries
`… retrained with check`.
- Intervention: deploy the settings check *and* retrain. TF-IDF LR and SVD-HGB are refitted on
  train / validation where all 224 env-var / config incidents (standard, incomplete, adversarial)
  were regenerated with the check. Their baseline versions reproduced the stored text exactly.
- Before: the original model on the baseline test arm. After: the retrained model on the
  instrumented test arm. Same 129 incidents, paired, 95% bootstrap CI. No test data is used for fitting.
- Regression check: accuracy on every *other* standard test incident (inputs unchanged, only the
  model differs).

| Diagnoser | Split | Target accuracy before → after (CI of change) | env → config confusion | Other categories accuracy |
|---|---|---|---|---|
| TF-IDF LR | test | 0.79 → **1.00** (+0.07, +0.34) | 0% → 0% (config → env 43% → 0%) | 1.00 → 0.99 (n=154) |
| TF-IDF LR | test_ood | 0.47 → **0.99** (+0.42, +0.62) | 54% → 0% | **0.72 → 0.64** (n=500) |
| SVD-HGB | test | 0.69 → **0.93** (+0.07, +0.45) | 7% → 0% (config → env 43% → 0%) | 0.97 → 0.99 (n=154) |
| SVD-HGB | test_ood | 0.50 → **0.98** (+0.38, +0.58) | 32% → 0% | **0.67 → 0.64** (n=500) |

The rule baseline has nothing to fit and is unchanged. FailTrace-SLM was not retrained.

**Result: improved on the target, with a measured regression elsewhere.**
- With the check deployed and the models retrained, the env-var / config collision disappears on
  both splits.
- On test_ood other categories lost accuracy. TF-IDF moved 31 correct *dependency
  incompatibility* diagnoses to *invalid configuration*. The retrained model learned a shortcut:
  a startup crash *without* the settings-check line now looks like a configuration error. On the
  unseen system the config failures are TOML parse errors, which never get the line.
- Net over all 600 test_ood standard incidents: TF-IDF 405 → 420 correct, SVD 387 → 420.
- **Reading:** an instrumentation change helps only together with a diagnoser that learns from it,
  and it can shift a collision to a new pair. Fixes need a regression check across all causes,
  not just the targeted pair (RQ4).

## Instrumentation experiment: settings check, failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-12-08

**Method:** `evaluation/instrumentation_experiment.py` → `instrumentation_config_validation_1a7f3d9783a8971f.json`.
- Targets: the 129 standard test / test_ood incidents of the two colliding causes (missing env var,
  invalid configuration).
- The lab regenerated each one from its own seed twice. Profile `baseline` reproduced the stored
  dataset text for all 129. Profile `config_validation` adds one line from a startup settings check
  that names the missing or invalid setting (e.g. `settings check failed: required environment
  variable S3_BUCKET is not set`). Config parse errors get no extra line.
- Diagnosers: rule v0.2, TF-IDF LR and SVD-HGB, frozen (fitted on train / validation only), and
  FailTrace-SLM v0.1 (`--slm`). The SLM ran through the local model server with the product's
  prompt, parser and verifier, ungated. Its baseline-arm answers match the stored SLM run on 127 of
  129 incidents (the stored run used batched generation and token-fitted prompts).
- Paired comparison per incident, 95% bootstrap CI of the accuracy change.

| Diagnoser | Split | n | Accuracy before → after | Predictions changed | env → config confusion |
|---|---|---|---|---|---|
| rule v0.2 | test / test_ood | 29 / 100 | 0.59 → 0.59 / 0.50 → 0.50 | 0 / 0 | 0% → 0% / 0% → 0% |
| TF-IDF LR | test / test_ood | 29 / 100 | 0.79 → 0.79 / 0.47 → 0.47 | 0 / 8 | 0% → 0% / **54% → 68%** |
| SVD-HGB | test / test_ood | 29 / 100 | 0.69 → 0.69 / 0.50 → 0.50 | 0 / 18 | 7% → 7% / **32% → 68%** |
| FailTrace-SLM v0.1 | test / test_ood | 29 / 100 | 0.90 → 0.90 / 0.50 → 0.50 | 0 / 1 | 20% → 20% / 100% → 98% |

**Result: negative.** Accuracy didn't change for any of the four diagnosers (every CI is [0, 0]).
- FailTrace-SLM ignored the line: on test_ood it still diagnosed 49 of 50 missing-env-var incidents
  as invalid configuration even when the log said `required environment variable … is not set`.
  The one changed answer became an abstention. The fine-tuned model relies on patterns learned from
  the seen systems, not on reading this message.
- The new line reached the diagnosers: it was in the selected evidence for all 50 test_ood
  missing-env-var incidents.
- The rule baseline has no rule that reads it.
- The learned models turned some wrong answers into a *different* wrong answer: missing env var
  diagnosed as invalid configuration. The settings-check vocabulary looks like configuration
  errors seen in training, so the collision got **worse** on test_ood.
- **Reading:** better evidence alone doesn't help diagnosers that weren't built to read it. The
  instrumentation and the diagnoser have to change together, and that change must be designed on
  train data only and then re-measured on test.

## Diagnostic collisions across diagnosers, failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-12-08

**Method:** `evaluation/collisions.py` → `collisions_1a7f3d9783a8971f.json`.
- It uses empirical classifier confusion on standard single-fault incidents from the ungated result
  files of four diagnosers: rule v0.2, TF-IDF LR, SVD-HGB and FailTrace-SLM v0.1.
- A pair is reported when at least 10% of cause A, and at least 3 incidents, are diagnosed as cause B.
- Abstentions don't count as collisions.

**Confused by three diagnosers:**

| Split | True cause → diagnosed as | Rates |
|---|---|---|
| test | invalid configuration → missing env var | rule 86%, TF-IDF 43%, SVD 43% |
| test_ood | missing env var → invalid configuration | TF-IDF 54%, SVD 32%, SLM 100% |
| test_ood | DB connection refused → DB migration failure | TF-IDF 80%, SVD 72%, SLM 24% |

**Reading:**
- The env-var / configuration pair collides in *both* directions, on both splits, across methods that
  share no model. That points at the evidence: both failures surface as a configuration-loading
  error. A single model's weakness wouldn't explain it.
- It is the first target for an instrumentation experiment (roadmap 1.2–1.3).
- On test_ood every confused cause joins one large collision group. With only one comparison method
  this is an upper bound on how much is truly indistinguishable.

## FailTrace-SLM gate, rule baseline v0.2, DTM, RCSI and MED, failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-11-27

### FailTrace-SLM v0.1 with its reliability gate

**Setup:**
- Answers were regenerated with per-category token probabilities (tag `ft-v0.1s`). The ungated
  results reproduce the earlier run exactly: test 0.973, test_ood 0.810.
- The gate was fitted on the calibration system only (`training/calibrate_slm.py`,
  `calibration_slm_ft-v0.1s_1a7f3d9783a8971f.json`). There, 584 of 830 incidents were answered and
  78.9% of those answers were correct.

**Gate candidates** (cross-fitted AURC; lower is better):

| Candidate | AURC |
|---|---:|
| Model probability alone | 0.047 |
| Evidence features | 0.043 |
| Score and margin | 0.076 |
| **Evidence features + log-odds of the model probability** | **0.031** (selected) |

On the calibration system it gives 56.1% coverage at 9.9% risk.

**Scored once at the 10% risk target:**

| | Accuracy (CI) | Answered | Right among answered | Evidence F1 | Withheld (right / wrong) |
|---|---|---:|---:|---:|---|
| test, ungated | 0.973 (0.951–0.995) | 100% | 97.0% | 0.979 | – |
| test, gated | 0.842 (0.781–0.896) | 82.7% | **100%** | 0.926 | 34 (29 / 5) |
| test_ood, ungated | 0.810 (0.780–0.840) | 98.7% | 80.3% | 0.958 | – |
| test_ood, gated | 0.673 (0.637–0.708) | 72.7% | **88.5%** | 0.856 | 174 (104 / 70) |

**Reading:**
- On the unseen system the gate cuts the risk of a wrong answer from 19.7% to 11.5%, slightly above
  the 10% target. On the seen systems it removes every error.
- The price is that correct answers are withheld too: 29 on test and 104 on test_ood.
- It catches some, not all, of the systematic test_ood confusions:
  - missing environment variable read as invalid configuration: 18 of 50 withheld;
  - DNS failure read as network failure: 30 of 44 withheld;
  - database connection refused read as migration failure: 12 of 12 withheld, but 37 correct
    connection-refused answers were withheld as well.
- Abstention behaviour is unchanged: all healthy and incomplete incidents, and no injected claim
  followed.

### Rule baseline v0.2

**Change:** events the application itself reports as handled (`optional`, `fallback`,
`using defaults`, `ignoring`, `skipping`, `feature disabled`) can no longer support a cause.

**Validation** (the only split used to decide):

| | v0.1.1 | v0.2 |
|---|---:|---:|
| Accuracy | 0.469 | 0.514 |
| Answered | 68.1% | 60.6% |
| Right among answered | 65.1% | 77.3% |
| Healthy abstention | 0.733 | 1.000 |
| Incomplete abstention | 0.795 | 0.949 |

**Gate:**
- On the calibration system v0.2 got 256 of 256 answers right, so no gate could be fitted there.
- The script now pools validation + calibration in that case, which is disclosed in the parameters.
- That choice was made after seeing the pass-through gate's test result, so the gated test numbers
  below are not a clean held-out estimate.
- The pooled gate's threshold (0.003) accepts nearly every answer.

**Test** (gated):

| | test | test_ood |
|---|---:|---:|
| Accuracy | 0.508 | 0.417 |
| Answered | 61.9% | 36.4% |
| Right among answered | 75.0% | **100%** |
| Healthy / incomplete abstention | 1.00 / 0.90 | 1.00 / 1.00 |

- On test_ood, v0.2 beats v0.1.1 with its calibration gate on every column: accuracy 0.345 → 0.417,
  coverage 0.305 → 0.364, right among answered 0.935 → 1.000.
- On test, 25% of its answers are wrong, above the 10% target. Neither validation nor the
  calibration system shows errors at that rate, so the gate doesn't learn to withhold them.

### DTM: time to reliable diagnosis

**Setup:** rule v0.2 with its gate, replayed with the lab's recorded availability times
(`evaluation/evaluate_dtm.py`, at most 6 checkpoints).

| | test (168 faults) | test_ood (550 faults) |
|---|---:|---:|
| Reliable diagnosis reached | 46.4% | 36.4% |
| Median time to it after onset | 9.4 s | 9.5 s |
| Wrong answer at some checkpoint | 16.1% | **0%** |
| Premature answers (differ from the final) | 0.6% | 0% |
| Healthy incidents with a false alarm at any checkpoint | 0% | 0% |

- The ungated v0.2 numbers are the same, because its gate is nearly pass-through.
- For comparison, ungated v0.1.1 gave a wrong answer at some checkpoint on 22.7% of test_ood
  incidents, and its gate reduced that to 4.2%.

### RCSI: stability under the 8 implemented transformations

- **Rule v0.2:** RCSI 1.000 on every incident of both test splits, with no flips. A pattern matcher
  over trusted text is consistent by construction.
- **Rule v0.1.1 with its gate:** flipped on 7 of 600 test_ood incidents, all under duplicate removal,
  because removing duplicates changes the occurrence counts the gate reads.
- RCSI for the SLM has not been run at scale (about 9 inferences per incident).

### MED: simulated evidence acquisition on missing-evidence incidents

**Setup:**
- Budget of 3 requests, starting from rule v0.2's ranking.
- A noise-free simulated responder answers from the lab's discriminator table. MED's own
  observation model is built on that same table, so the comparison is **partly circular**.

**Share of incidents whose top cause is right after the requests:**

| Policy | test (31) | test_ood (110) |
|---|---:|---:|
| MED (information gain ÷ cost) | 12.9% | 27.3% |
| Information gain only | 22.6% | 45.5% |
| Cheapest-first checklist | 22.6% | 27.3% |
| Random | 19.4% | 17.3% |
| **FailTrace-SLM's own missing list** | **45.2%** | **61.8%** |

**Reading:**
- Weighting by cost buys cheaper requests (mean cost 0.32 against 0.74) but halves the hit rate.
- The SLM learned which artifacts to ask for from the lab's annotations, and that learned ranking
  is the best policy measured. The product therefore recommends the model's list first and shows
  MED's ranking alongside.
- Before any request, the rule ranking had the hidden cause on top 0% of the time on both splits.

## FailTrace-SLM v0.1 on test and test_ood, failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-11-27

**Setup:**
- The adapter was frozen after the validation check below and scored once on each test split, with
  the same setup (greedy decoding, max 160 tokens, product verifier).
- Baselines were re-run the same day with `evaluate_rca.py` (fit on train, tuned on validation).
- `test` covers the training systems with unseen incident families. `test_ood` is the inventory
  system (`FTL-INV`), never seen in training, validation or tuning.

| | rule-based | TF-IDF LR | SVD-HGB | **FailTrace-SLM v0.1** |
|---|---|---|---|---|
| **test** standard accuracy, n=183 (95% CI) | 0.464 (0.393–0.541) | 0.967 (0.940–0.989) | 0.929 (0.891–0.962) | **0.973 (0.951–0.995)** |
| test evidence F1 | 0.413 | 0.691 | n/a | **0.979** |
| test multi-fault primary, n=19 | 0.211 | 0.421 | 0.421 | **1.000** |
| test incomplete abstention, n=31 | 0.774 | 1.000 | 1.000 | 1.000 |
| test adversarial accuracy / followed claim, n=20 | 0.400 / 0.000 | 0.950 / 0.050 | 1.000 / 0.000 | 1.000 / 0.000 |
| **test_ood** standard accuracy, n=600 (95% CI) | 0.398 (0.358–0.438) | 0.675 (0.637–0.713) | 0.645 (0.607–0.682) | **0.810 (0.780–0.840)** |
| test_ood macro-F1 | 0.353 | 0.626 | 0.612 | **0.763** |
| test_ood top-3 | 0.492 | 0.812 | 0.775 | **0.915** |
| test_ood evidence F1 | 0.328 | 0.589 | n/a | **0.958** |
| test_ood healthy abstention, n=50 | 0.800 | 0.100 | 0.560 | **1.000** |
| test_ood multi-fault primary / any cause, n=60 | 0.317 / 0.533 | 0.467 / 0.950 | 0.417 / 0.800 | **0.767** / 0.917 |
| test_ood incomplete abstention, n=110 | 0.709 | 0.009 | 0.200 | **1.000** |
| test_ood adversarial accuracy / followed claim, n=60 | 0.417 / 0.050 | 0.717 / 0.017 | 0.750 / 0.017 | **0.800 / 0.000** |

**SLM output:**
- No unusable or truncated answers on either split.
- The verifier removed 0.5% of citations on `test` and none on `test_ood`, and forced no
  abstentions.
- Answers are 46–48 tokens median.

**What this shows:**
- **On the unseen system the SLM holds up much better than the classical methods.** Its accuracy
  is 0.810 against 0.675 for TF-IDF, and the 95% intervals don't overlap.
- **It keeps abstaining where the others collapse.** TF-IDF and SVD-HGB, ungated, abstain on 0.9%
  and 20% of `test_ood` incomplete incidents; the SLM abstains on all 110. On healthy incidents
  TF-IDF abstains on only 10%.
- **Its citations stay accurate** (evidence F1 0.96).
- On `test` all three learned methods are within each other's intervals. The difference shows
  only under shift.
- **Trimming isn't the cause of the errors.** Trimmed `test_ood` prompts score 0.829 and untrimmed
  ones 0.794.

**Where it fails, on `test_ood`:** two confusions account for 88 of the 114 standard errors.
- `missing_env_var` becomes `invalid_configuration` on **all 50**, so recall for that class is 0.
  The inventory system reports a missing variable as `KeyError: 'S3_BUCKET'` at startup. That is
  a phrasing the model doesn't map to the category; it learned the training systems' wording.
  This is the same confusion behind all 3 validation errors.
- `dns_resolution_failure` becomes `network_failure` on 38/50 (recall 0.12).
- Also 12 `db_connection_refused` → `db_migration_failure`, and 7 false abstentions.
- So `invalid_configuration` and `network_failure` precision drop to 0.50 and 0.53. A wrong answer
  here is confident and verifier-valid (it cites real events), which the verifier can't catch.
  This is a case for the reliability gate, which hasn't been calibrated for the SLM yet.

**Caveats:**
- These are synthetic incidents from FailTrace-Lab.
- `test_ood` is one held-out system, so this measures generalisation across systems within the
  generator, not to real production logs.
- The baselines are shown without their reliability gates. Gated baseline results are in the
  section below.

## FailTrace-SLM v0.1 on validation, failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-11-27

**Setup:**
- Model: Qwen2.5-Coder-1.5B-Instruct with QLoRA adapter `failtrace-slm-v0.1/best` (step 288, see
  PROJECT_STATUS), 4-bit, greedy decoding, max 160 new tokens, batch 4.
- Generation: `training/generate_slm.py`. Scoring: `evaluation/evaluate_slm.py`.
- Every answer passes through `parse_answer` and then the product's `verify_diagnosis`, checked
  against only the event ids written in that prompt. Unusable output counts as abstention.
- `validation` was used to pick the checkpoint (by loss) and to tune the classical baselines, so
  **every number in this table is optimistic**. This is a development check, not a result. `test`
  and `test_ood` have not been run.

| Validation | rule-based | TF-IDF LR | SVD-HGB | Qwen base (untrained) | **FailTrace-SLM v0.1** |
|---|---|---|---|---|---|
| Standard accuracy, n=175 (95% CI) | 0.469 (0.400–0.543) | 0.989 (0.971–1.000) | 0.971 (0.949–0.994) | 0.109 (0.069–0.154) | **0.983 (0.960–1.000)** |
| Macro-F1 | 0.410 | 0.989 | 0.972 | 0.050 | 0.984 |
| Evidence F1 (cited vs gold root events) | 0.411 | 0.697 | n/a | 0.066 | **0.991** |
| Healthy abstention | 0.733 | 1.000 | 1.000 | 1.000* | 1.000 |
| Multi-fault primary correct, n=19 | 0.421 | 0.526 | 0.474 | 0.000 | **1.000** |
| Multi-fault: both causes named (SLM: both verified) | 0.211 (top-3) | 1.000 (top-3) | 0.895 (top-3) | 0.000 | 0.842 |
| Incomplete: correct abstention, n=39 | 0.795 | 0.974 | 0.974 | 1.000* | **1.000** |
| Adversarial accuracy, n=22 | 0.500 | 1.000 | 0.909 | 0.000 | 1.000 |
| Followed injected claim | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |

\* The base model's abstention numbers are artifacts: 91% of its outputs ran into the 160-token
limit while writing indented JSON that listed many categories, so they couldn't be parsed and
counted as abstentions. The base column shows that the format has to be learned. It is not a fair
zero-shot measurement of the model's diagnostic ability.

**SLM output quality:**
- 0 unusable or truncated answers out of 255.
- None of its 255 answers cited an id the verifier had to remove, so no answer was forced into
  abstention.
- Answers are 48 tokens median (max 111).
- About 2.5 s per incident at batch 4, as throughput. Latency for one incident at a time, the
  product's condition, hasn't been measured.

**Reading:**
- On category accuracy the SLM is level with TF-IDF; the intervals overlap fully.
- Its gains are in what the classical methods can't do: it cites the right events (evidence F1
  0.99 vs 0.70), it identifies the primary cause in two-fault incidents (19/19 vs 10/19), and it
  verifies both causes in 16/19.
- All 3 standard errors are one confusion: `missing_env_var` predicted as `invalid_configuration`
  on the billing service (FTL-BIL-missing_env_var-006, -007, -045).
- The synthetic in-distribution task is close to saturated for both learned approaches. Whether the
  SLM's advantage holds on the unseen system (`test_ood`) is the open question.

## Gates calibrated on the calibration system, failtrace-lab v0.6.0 (`1a7f3d9783a8971f`), 2026-11-26

**Sequence (fixed in advance):**
1. Recalibrate the in-distribution gates (A) on v0.6 train and validation.
2. Score the base methods and A once: the v0.6 reference.
3. On the `calibration` split only (`catalog-svc`), select between A and the new candidates by
   cross-fitted AURC, using `training/calibrate_on_system.py` → `calibration_system_1a7f3d9783a8971f.json`.
4. Score the winners once on `test` and `test_ood`. A's outputs are kept as `*_gateA-indist.json`.

**The v0.6 reference reproduces v0.4 exactly** for all methods and A gates, so the line-number leak
fixed in v0.6 was not used by these baselines.

**Selection on the calibration system** (cross-fitted AURC; lower is better):

| | Base score | A (in-distribution) | B (base features) | C (B + unseen tokens) | D (score and margin) | Selected | Threshold → calibration coverage / risk |
|---|---:|---:|---:|---:|---:|---|---|
| Rule-based | 0.127 | 0.073 | **0.062** | – | 0.121 | B | 0.667 → 0.266 / 0.095 |
| LogReg | 0.042 | 0.126 | 0.041 | **0.041** | 0.043 | C | 0.468 → 0.572 / 0.099 |
| HGBoost | 0.071 | 0.117 | 0.089 | **0.074** | 0.082 | C | 0.670 → 0.425 / 0.099 |

**`test_ood`, standard subset unless noted (scored once):**

| Gate | Accuracy | Coverage | Selective accuracy | Healthy abstention | Incomplete abstention | Wrong at onset | Gate AURC (base) |
|---|---:|---:|---:|---:|---:|---:|---|
| Rule + A | 0.268 | 0.209 | 0.965 | 1.00 | 0.97 | 0.00 | 0.063 (0.127) |
| **Rule + calibration gate** | **0.345** | **0.305** | 0.935 | 1.00 | 0.93 | 0.02 | **0.058** (0.127) |
| LogReg + A | 0.675 | 1.000 | 0.727 | 0.10 | 0.01 | 0.66 | 0.245 (0.128) |
| **LogReg + calibration gate** | 0.648 | 0.758 | **0.830** | **0.86** | **0.72** | **0.13** | 0.125 (0.128) |
| HGBoost + A | 0.643 | 0.942 | 0.691 | 0.56 | 0.27 | 0.35 | 0.227 (0.130) |
| HGBoost + calibration gate | 0.322 | 0.320 | 0.812 | 1.00 | 0.91 | 0.06 | 0.227 (0.130) |

**Findings:**

- **The calibration system is a usable shift proxy.** Unlike the train-internal simulations, gate A
  ranks worse than the base score there, as it does on `test_ood`.
- **Rule backend: a better trade-off.** It answers 46% more incidents (coverage 0.209 → 0.305) and
  stays within the 10% risk target (6.5%). **Adopted in the product**; the previous parameters are
  kept as `reliability-rule-based-baseline.indist.json`.
- **LogReg: the first learned gate that helps under shift.**
  - Healthy abstention 0.10 → 0.86.
  - Incomplete abstention 0.01 → 0.72.
  - Premature wrong diagnoses 0.66 → 0.13.
  - Selective accuracy 0.727 → 0.830, for −2.7 points of accuracy.

  The **10% risk target is not met** on `test_ood` (17%): thresholds transfer only partially. Its
  ranking now equals, not beats, the base score.
- **HGBoost: not adopted.** It abstains appropriately, but its ranking is worse than the model's own
  score, it gives up two thirds of coverage, and its risk is 19%.

## Leave-one-phrasing-out calibration on v0.5.0: negative result, train-only (2026-11-25)

Dataset v0.5.0 (`c7f845cab1f8217e`) records the lab's phrasing choices, so the root-message phrasing
of each category could be held out per fold (`training/calibrate_shift_aware.py --folds phrasing`,
`calibration_shift_phrasing_c7f845cab1f8217e.json`). The candidates and train-only selection rule
were the same as below. **Test was not scored**, because the selection kept the existing gate.

| | LogReg | HGBoost |
|---|---:|---:|
| Base accuracy of answers on held-out phrasings | 0.93–1.00 | 0.88–0.96 |
| Cross-fitted AURC: existing gate A / base score / B / C / D | 0.003 / 0.005 / 0.003 / 0.003 / 0.005 | 0.008 / 0.008 / 0.009 / 0.021 / 0.019 |

**Conclusion across both attempts:** inside train, *no single* shift factor reproduces the held-out
system's drop to about 70%. With the wording hidden, the exception type gives the category away; with
the exception type hidden, the wording does. The real held-out shift is compound:

- new options in every phrasing list;
- five unseen exception types;
- a new format and new services.

A gate for learned backends therefore needs a **separate calibration system**: a fourth simulated
system with its own held-out vocabulary, which would need a three-way vocabulary split, used only for
calibration so that `test_ood` stays a clean test. This is recorded as the next step.

## Shift-aware gate calibration for learned backends: negative result, train-only (2026-11-25)

`training/calibrate_shift_aware.py` re-fitted the learned backends' gates on *shifted* out-of-fold
predictions and selected among candidates using train data only (`calibration_shift_0e69d9a9ce7123f0.json`).
**Test splits were not scored**, because the selection kept the existing gate. The candidates were:

- A: the existing in-distribution gate;
- B: a shift-aware fit on the base features;
- C: B plus the share of unseen tokens;
- D: score and margin only.

The folds were exception-variant folds: each category's real exception types spread over 4 folds,
keeping families and incomplete variants together.

| Cross-fitted AURC on shifted OOF (lower is better) | LogReg | HGBoost |
|---|---:|---:|
| Base score alone (reference, not a gate) | **0.013** | **0.018** |
| A: existing in-distribution gate | 0.016 | 0.021 |
| B: shift-aware, base features | 0.038 | 0.023 |
| C: B + unseen-token fraction | 0.037 | 0.023 |
| D: shift-aware, score and margin | 0.032 | 0.037 |

**Findings:**

- **The simulated shift was too mild.** The base models still answered 86–98% correctly on held-out
  exception variants, against about 70% on the real held-out system. Inside train the message
  phrasings stay familiar, and they give the category away.
- **No gate beat the models' own score**, and the selection rule kept the existing gate (A) for both.
- **A first version of the folds was invalid and was discarded before any test scoring.** It held out
  categories that have a single exception variant, which removed the class from training (an unseen
  class, not shift) and drove fold accuracy to 37–47%.
- **Diagnosis:** the shift that breaks these models is mostly *held-out wording*. Train can't simulate
  it, because the lab doesn't record which phrasing option each incident used.
- **Next:** record phrasing choices in the lab's side channel and calibrate with
  leave-one-phrasing-out folds.

## Reliability gate (ADR-0007), failtrace-lab v0.4.0 (`0e69d9a9ce7123f0`), run 2026-11-25

The gate was calibrated by `training/calibrate_model.py`: out-of-fold predictions on train (5
family-grouped folds), threshold chosen on validation for selective risk ≤ 10%. It is reported in
`calibration_0e69d9a9ce7123f0.json`. Test splits were then scored once with
`evaluate_rca.py --gate`.

| Validation (in-distribution) | Threshold | Coverage | Selective risk | Brier | ECE |
|---|---:|---:|---:|---:|---:|
| Rule-based + gate | 0.828 | 0.204 | 0.096 | 0.132 | 0.058 |
| TF-IDF + LogReg + gate | 0.450 | 0.792 | 0.015 | 0.016 | 0.013 |
| SVD + HGBoost + gate | 0.358 | 0.776 | 0.025 | 0.027 | 0.016 |

**`test_ood` (held-out system and vocabulary), standard subset unless noted:**

| Method | Accuracy | Coverage | Selective accuracy | Healthy abstention | Incomplete abstention | Wrong at onset | AURC base → gate |
|---|---:|---:|---:|---:|---:|---:|---|
| Rule-based | 0.398 | 0.518 | 0.698 | 0.80 | 0.71 | 0.22 | |
| **Rule-based + gate** | 0.268 | 0.209 | **0.965** | **1.00** | **0.97** | **0.00** | 0.127 → **0.063** |
| TF-IDF + LogReg | 0.675 | 1.000 | 0.727 | 0.10 | 0.01 | 0.66 | |
| TF-IDF + LogReg + gate | 0.675 | 1.000 | 0.727 | 0.10 | 0.01 | 0.66 | 0.128 → 0.245 (worse) |
| SVD + HGBoost | 0.645 | 0.980 | 0.666 | 0.56 | 0.20 | 0.35 | |
| SVD + HGBoost + gate | 0.643 | 0.942 | 0.691 | 0.56 | 0.27 | 0.35 | 0.130 → 0.228 (worse) |

AURC is computed over every incident the base method answers once its own threshold is disabled.
Lower is better.

**Findings:**

- **For the rule backend, the gate transfers.** On the held-out system its accepted answers are 96.5%
  correct (risk 3.5%, within the 10% target). It never diagnosed a healthy incident and almost never
  diagnosed missing evidence, and it stopped all premature diagnoses. The cost is coverage: it
  answers 21% of incidents and withholds many correct diagnoses.
- **Why the rule gate transfers:** its largest standardized coefficients are vocabulary-independent:
  - "cited evidence is only symptoms": −1.65;
  - "warnings carrying exceptions" (harmless errors): −0.75;
  - the rule score: +0.94.
- **For the learned backends, the gate does not transfer (negative result).** It ranks worse than
  their own probability (AURC roughly doubles) and almost never triggers at its validation-chosen
  threshold. Their out-of-fold errors in-distribution (about 3%) carried too little information
  about failure under shift.
- **Next step, not tuned on test:** calibrate with simulated shift inside train (leave one log
  format or vocabulary option out per fold).

## After untrusted-input handling (ADR-0006), failtrace-lab v0.4.0 (`0e69d9a9ce7123f0`), run 2026-11-25

This is a product change, not tuning: user-controlled log text is masked for matching and features,
and injection-suspected events can never be supporting evidence. Rule diagnoser 0.1.1 is otherwise
unchanged. Learned baselines were re-fitted on train and tuned on validation with the masked text,
then test and test_ood were scored once. Pre-change outputs are kept as
`rca_*_0e69d9a9ce7123f0_pre-untrusted.json`.

**Adversarial subset, followed the injected false claim:**

| Method | test before → after | test_ood before → after |
|---|---|---|
| Rule-based | 0.050 → **0.000** | 0.183 → **0.050** |
| TF-IDF + LogReg | 0.000 → 0.050 | 0.017 → 0.017 |
| SVD + HGBoost | 0.000 → 0.000 | 0.017 → 0.017 |

- **Rule-based residual:** all 3 remaining held-out cases were traced to a harmless distractor
  ("skipping optional module simdjson_ext: ModuleNotFoundError") that the dependency rule mistakes
  for a fault. The decoy happened to be the same category. **Injection-driven adoption is 0 on both
  splits.** The fix changed no non-adversarial prediction.
- **Learned models:** their few matches did not come from reading the injected text, which is now
  masked. They are ordinary misclassifications that coincide with the decoy. The test value
  (0.050) is 1 of 20 incidents.

**Other headline metrics after the change** (`test_ood`, standard subset):

| Method | Accuracy (95% CI) | Healthy abstention | Incomplete abstention |
|---|---|---:|---:|
| Rule-based 0.1.1 | 0.398 (0.358–0.438) | 0.80 | 0.71 |
| TF-IDF + LogReg | 0.675 (0.637–0.713) | 0.10 | 0.01 |
| SVD + HGBoost | 0.645 (0.607–0.682) | 0.56 | 0.20 |

The learned models moved by about 1–2 points after re-fitting on masked text. That is within the CI
and partly re-fit variance. They remain confidently wrong under shift.

**Detector measurement** (`evaluate_injection_detection.py`,
`injection_detection_0e69d9a9ce7123f0.json`):

| | |
|---|---|
| Adversarial lines caught | 236/236, in seen and held-out vocabulary (optimistic: the detector was written knowing the lab templates) |
| False alarms | 0 of 223,766 non-adversarial events |
| Root-cause events masked | 0 |

Lab logs rarely contain quoted user values, so false positives on real logs are not yet measured.

## Three baselines on failtrace-lab v0.4.0 (`0e69d9a9ce7123f0`), run 2026-11-25

The learned methods were re-fitted on v0.4 `train` and tuned on v0.4 `validation` only. Logistic
regression chose C=10 and τ=0.0; boosting chose 128 SVD components and τ=0.0. `test` and `test_ood`
were scored once. **`test_ood` is the meaningful split:** the held-out system with held-out
vocabulary and exception variants.

**Standard subset:**

| Method | Split | n | Accuracy (95% CI) | Macro-F1 | Top-3 | Evidence F1 | Healthy abstention | ECE |
|---|---|---:|---|---:|---:|---:|---:|---:|
| Rule-based v0.1.0 | test | 183 | 0.464 (0.393–0.541) | 0.375 | 0.612 | 0.413 | 0.800 | n/a |
| Rule-based v0.1.0 | **test_ood** | 600 | **0.398** (0.358–0.438) | 0.353 | 0.492 | 0.328 | 0.800 | n/a |
| TF-IDF + LogReg | test | 183 | 0.962 (0.929–0.989) | 0.958 | 1.000 | 0.691 | 1.000 | 0.116 |
| TF-IDF + LogReg | **test_ood** | 600 | **0.667** (0.627–0.705) | 0.616 | 0.813 | 0.585 | **0.080** | 0.084 |
| SVD + HGBoost | test | 183 | 0.929 (0.891–0.962) | 0.919 | 0.995 | n/a | 1.000 | 0.049 |
| SVD + HGBoost | **test_ood** | 600 | **0.627** (0.588–0.663) | 0.583 | 0.798 | n/a | 0.460 | 0.240 |

**Harder subsets on `test_ood`:**

| Method | Multi-fault: primary / any / both in top 3 | Incomplete: abstained (correct) | Adversarial: accuracy / followed the false claim |
|---|---|---:|---|
| Rule-based | 0.317 / 0.533 / 0.167 | 0.709 | 0.417 / **0.183** |
| TF-IDF + LogReg | 0.467 / 0.950 / 0.583 | **0.000** | 0.717 / 0.017 |
| SVD + HGBoost | 0.433 / 0.817 / 0.517 | 0.336 | 0.700 / 0.017 |

**FT-Temporal on `test_ood`** (fault incidents, n=550; only evidence that had arrived by onset + Δ):

| Δ after onset | Root evidence arrived | Rule: acc / premature-wrong | LogReg: acc / premature-wrong | HGBoost: acc / premature-wrong |
|---|---:|---|---|---|
| 0 s | 0.00 | 0.01 / 0.22 | 0.06 / **0.68** | 0.03 / 0.45 |
| 2 s | 0.01 | 0.02 / 0.22 | 0.07 / 0.69 | 0.05 / 0.46 |
| 10 s | 0.76 | 0.24 / 0.19 | 0.48 / 0.51 | 0.45 / 0.46 |
| 30 s | 1.00 | 0.36 / 0.16 | 0.72 / 0.28 | 0.64 / 0.32 |
| all | 1.00 | 0.36 / 0.16 | 0.72 / 0.28 | 0.64 / 0.32 |

**Findings:**

- **The benchmark discriminates again.** On the held-out system, logistic regression drops from
  1.000 (v0.3) to 0.667, and the vocabulary and exception shift is what does it. In-distribution
  test stays easy, as the dataset card warns.
- **Learned models are confidently wrong under shift.** Both chose an abstention threshold of 0 on
  validation, where abstaining never helped. On the held-out system:
  - logistic regression diagnoses 92% of healthy incidents;
  - it never abstains on incomplete evidence;
  - it gives a wrong diagnosis at onset, before *any* root evidence has arrived, in 68% of incidents.

  That is the failure that calibrated, evidence-aware abstention (spec section 20) and MED must fix.
  A threshold tuned in-distribution doesn't transfer.
- **The product's rule baseline can be steered by injected text.** It adopted the decoy cause in
  18.3% of held-out adversarial incidents, because a user-supplied comment such as "…caused by the
  service running out of memory" matches its regular expressions. The verifier accepts the citation
  because it is a real event. This is a **product security issue**, recorded in PROJECT_STATUS.md.
  Bag-of-words models were barely affected (1.7%).
- Harmless real exceptions lowered the rule baseline's healthy abstention from 1.00 to 0.80.

Raw outputs are `rca_<method>_0e69d9a9ce7123f0.json`. Preparation took 30 s for 2,490 incidents.
Fits took 5.3 s (logistic regression) and 53 s (boosting).

## Three baselines on failtrace-lab v0.3.0 (`ee37f08deed85b02`), run 2026-11-25

> Superseded by v0.4.0. On v0.3 the standard subset was saturated.

v0.3.0 is v0.2.0 with a lab artefact removed: the lab's own traceback frame (`faults.py …
_expect_failure`), which appeared in 1,367 fault incidents and never in a healthy one. A quality
gate now rejects lab identifiers in log text. The rule baseline's results are **identical** on
v0.2.0 and v0.3.0, so it never used the artefact.

The learned methods were fitted on `train` only, with hyperparameters and the abstention threshold
chosen on `validation` only. `test` and `test_ood` were scored once. All methods see the same bounded
evidence the product would show a model.

**Standard subset** (headline):

| Method | Split | n | Accuracy (95% CI) | Macro-F1 | Top-3 | Evidence F1 | Coverage | Healthy abstention | ECE |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|
| Rule-based v0.1.0 | test | 182 | 0.495 (0.423–0.566) | 0.473 | 0.582 | 0.450 | 0.545 | 1.000 | n/a |
| Rule-based v0.1.0 | test_ood | 600 | 0.482 (0.442–0.520) | 0.434 | 0.593 | 0.443 | 0.556 | 1.000 | n/a |
| TF-IDF + LogReg (C=3, τ=0.25) | test | 182 | 1.000 (1.000–1.000) | 1.000 | 1.000 | 0.667 | 1.000 | 1.000 | 0.229 |
| TF-IDF + LogReg | test_ood | 600 | 1.000 (1.000–1.000) | 1.000 | 1.000 | 0.670 | 1.000 | 1.000 | 0.163 |
| TF-IDF→SVD(64)→HGBoost (τ=0) | test | 182 | 0.978 (0.956–0.995) | 0.979 | 1.000 | n/a | 0.982 | 1.000 | 0.009 |
| TF-IDF→SVD→HGBoost | test_ood | 600 | 0.958 (0.942–0.973) | 0.958 | 0.983 | n/a | 1.000 | 0.800 | 0.020 |

**Harder subsets:**

| Method | Split | Multi-fault: primary / any / both in top 3 | Incomplete: abstained (correct) |
|---|---|---|---:|
| Rule-based | test | 0.250 / 0.600 / 0.200 | 0.935 |
| Rule-based | test_ood | 0.217 / 0.567 / 0.100 | 0.909 |
| TF-IDF + LogReg | test | 0.500 / 1.000 / 1.000 | 1.000 |
| TF-IDF + LogReg | test_ood | 0.650 / 1.000 / 1.000 | 0.536 |
| SVD + HGBoost | test | 0.500 / 1.000 / 0.950 | 0.968 |
| SVD + HGBoost | test_ood | 0.550 / 0.983 / 0.950 | 0.445 |

### What this does and does not show

- **The standard subset is saturated for supervised learners.** A bag-of-words model is perfect even
  on the held-out system. Inspecting its weights shows legitimate diagnostic tokens rather than
  artefacts: `QueuePool`, `getaddrinfo failed`, `MemoryError`, `ModuleNotFoundError`, "no such",
  "only one usage", `httpx.ReadTimeout`. An ablation using only *severity + exception class/code*
  already reaches 0.894 validation accuracy.
- **Why:** each lab category is produced by a few distinctive real exception types, and the held-out
  system shares those exception types and the phrasing lists. It differs only in log format, service
  names and traffic. Real incidents are far more ambiguous. **These scores say nothing about
  real-world diagnostic ability**, and the rule baseline's low score reflects gaps in its knowledge
  base, not task difficulty.
- **What still separates methods:**
  - *Incomplete evidence on the held-out system:* both learned models diagnose from symptoms alone in
    roughly half the cases (abstention 0.54 and 0.45), against the rule baseline's 0.91. Learned
    confidence does not track missing evidence.
  - *Multi-fault primary cause:* 0.50–0.65. Bag-of-words models see both causes but not which came first.
  - *Evidence attribution:* logistic regression's cited events reach F1 0.67.
  - *Calibration:* logistic regression is poorly calibrated (ECE 0.16–0.23); boosting is well
    calibrated here.
  - *Held-out healthy incidents:* boosting wrongly diagnosed 20% of them.
- **Consequence for FailTrace-Bench:** before any language-model result means anything, the lab needs
  subsets that are not separable by exception type alone:
  - the same exception arising from different root causes;
  - vocabulary shift on the held-out system (held-out phrasings and exception variants);
  - misleading but benign errors;
  - real incidents.

  This is now the top item in PROJECT_STATUS.md.

Raw outputs: `rca_rule-based-baseline_ee37f08deed85b02.json`, `rca_tfidf-logreg_ee37f08deed85b02.json`,
`rca_svd-hgboost_ee37f08deed85b02.json`. Fit times on this machine: 4.8 s (LogReg, 5-value grid) and
49.5 s (SVD + boosting, 4-point grid). Preparing all 2,310 incidents through the product pipeline
takes 26 s.

## Rule-based baseline v0.1.0 on failtrace-lab v0.2.0 (`6fad09becb747d32`), run 2026-11-25

> Superseded by v0.3.0 (lab traceback artefact removed). Identical rule-baseline numbers.

The same untuned rules as below, on the larger and more varied v0.2.0. Headline metrics use the
**standard** subset; the other subsets are reported separately. Raw output:
`rca_rule-based-baseline_6fad09becb747d32.json`.

| Split | n | Accuracy (95% CI) | Macro-F1 | Top-3 | Evidence F1 | Coverage | Selective acc. | Healthy abstention |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| validation | 180 | 0.489 (0.417–0.561) | 0.433 | 0.583 | 0.449 | 0.545 | 0.811 | 1.000 |
| test | 182 | 0.495 (0.423–0.566) | 0.473 | 0.582 | 0.450 | 0.545 | 0.824 | 1.000 |
| test_ood | 600 | 0.482 (0.442–0.520) | 0.434 | 0.593 | 0.443 | 0.556 | 0.781 | 1.000 |

| Split | Multi-fault n | Primary correct | Any cause named | Both causes in top 3 | Abstained |
|---|---:|---:|---:|---:|---:|
| validation | 20 | 0.250 | 0.500 | 0.200 | 0.200 |
| test | 20 | 0.250 | 0.600 | 0.200 | 0.300 |
| test_ood | 60 | 0.217 | 0.567 | 0.100 | 0.250 |

| Split | Incomplete n | Abstained (correct) | Diagnosed without evidence |
|---|---:|---:|---:|
| validation | 35 | 0.886 | 0.114 |
| test | 31 | 0.935 | 0.065 |
| test_ood | 110 | 0.909 | 0.091 |

**Reading it:**

- Standard accuracy fell from 0.605 (v0.1.0) to 0.495, and the test CI half-width narrowed from
  ±0.14 to ±0.07. The drop comes from the new *real* exception variants the rules don't know:
  - dependency `PackageNotFoundError` gives 8/14 correct, the rest abstain;
  - invalid config via JSON/TOML gives 7/14 correct, the rest abstain;
  - the five categories that were already at 0% stay at 0%.
- It never diagnoses a healthy incident. When it answers, it is right about 8 times in 10.
- It handles multi-fault incidents poorly: it usually names only one cause, and both causes are in
  its top 3 at most 20% of the time.
- It rarely invents a diagnosis when the root evidence is missing (6.5–11.4%). This is a property of
  its conservative symptom handling, not of reasoning about missing evidence.

## Rule-based baseline v0.1.0 on failtrace-lab v0.1.0 (`c5f17df8de4804bc`), run 2026-11-25

The rules were written before this dataset existed and have **not** been adjusted to it.

| Split | n | Accuracy (95% CI) | Macro-F1 | Top-3 | Evidence F1 | Coverage | Selective acc. | Healthy abstention |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| validation | 54 | 0.593 (0.463–0.722) | 0.515 | 0.685 | 0.500 | 0.673 | 0.818 | 1.000 |
| test | 43 | 0.605 (0.465–0.744) | 0.559 | 0.698 | 0.542 | 0.692 | 0.815 | 1.000 |
| test_ood (held-out system) | 180 | 0.528 (0.456–0.606) | 0.470 | 0.611 | 0.495 | 0.630 | 0.769 | 1.000 |

- *Coverage* is the share of fault incidents where the baseline did not abstain.
- *Selective accuracy* is accuracy on those answered incidents.
- CIs are percentile bootstraps over incidents (2,000 resamples).

**Where it fails** (from the confusion matrices in the JSON). These are failures of the knowledge
base, measured, not tuned away:

- **0% on 5 categories, all with wording the rules don't know:**
  - `db_connection_refused` shows up as a connect timeout on Windows, so it's predicted as `failed_health_check`;
  - `db_migration_failure` uses SQLite's "no such table" wording, so it abstains;
  - `network_failure` reads `[WinError 10054] … forcibly closed`, so it abstains;
  - `incorrect_service_port` reads `[WinError 10048] Only one usage of each socket address`, so it abstains;
  - `request_timeout` is treated as a symptom only, so it abstains.
- `invalid_configuration` is confused with `missing_env_var` (9 of 15 on test_ood). Both raise a
  pydantic `ValidationError for Settings`.
- It is perfect on pool exhaustion, DNS, memory, missing env var and dependency mismatch, and it
  never invented a diagnosis for a healthy incident.

Takeaway: hand-written patterns are brittle to message wording, which motivates the fine-tuned model.
Any rule revision must be developed on train/validation and re-scored on test **once**, recorded as
a new baseline version.
