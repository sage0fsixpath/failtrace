# Dataset card: failtrace-lab v0.6.0

FailTrace's labelled incident set, made entirely by **controlled fault injection** in FailTrace-Lab.
It contains no real production incidents and no third-party data.

| Version | Change | Fingerprint |
|---|---|---|
| **0.6.0** | **Calibration system and split:** `catalog-svc`, with its own formats (Python logging, syslog), services, a third vocabulary pool (`calib`) and calibration-only real fault variants. Its 830 incidents form the `calibration` split, used only to fit and threshold reliability gates. **Label-leak fix:** neutral lab traceback frames kept the lab's real line number, which identified the fault function and so the category; they now use a constant line. | `1a7f3d9783a8971f` |
| 0.5.0 | Side channel `generation_choices`: which phrasing and variant option the lab drew per incident, and at which line. Log text identical to 0.4.0. | `c7f845cab1f8217e` |
| 0.4.0 | Harder benchmark: shared exception types across causes, vocabulary and exception-variant shift for the held-out system, alarming-but-harmless real errors, an adversarial subset, and a temporal evaluation mode | `0e69d9a9ce7123f0` |
| 0.3.0 | Removed a lab traceback artefact (`faults.py … _expect_failure`) and added the label-leak gate | `ee37f08deed85b02` |
| 0.2.0 | 2,310 incidents, three subsets, format and exception variety | `6fad09becb747d32` |
| 0.1.0 | 540 incidents, single fault | `c5f17df8de4804bc` |

Older versions can't be regenerated with the current code because the repository isn't under version
control yet; their files and results remain in `datasets/processed/` and `evaluation/results/`.

**v0.6.0 against v0.5.0 (verified):** for the 2,490 incidents of the original three systems, the
*only* text difference is the neutral-frame line number. Split and family are unchanged for all of
them. The three baselines and their in-distribution gates score identically on v0.6.0 and v0.4.0, so
none of them used the line-number leak: classical features mask numbers, and the rules ignore them.
A fine-tuned language model would have seen it. A test now asserts that neutral frames look identical
for every category.

> **How to read results:** the in-distribution `test` split is still easy for supervised learners
> (93–96% accuracy), because it shares vocabulary with training. The held-out system
> (`test_ood`) is the discriminating split: it has new phrasings, five root exception types never
> seen in training, and a new format and services. Even there, this is a simulated environment.
> No score here measures real-world diagnostic ability.

| | |
|---|---|
| Records | **3,320**: 2,400 standard, 240 multi-fault, 440 incomplete-evidence, 240 adversarial |
| Families | 2,674 (548 near-duplicate pairs) |
| Systems | `orders-api`, `billing-worker` (seen vocabulary); `inventory-svc` (**held out**, held-out vocabulary, `test_ood`); `catalog-svc` (**calibration only**, `calib` vocabulary) |
| Splits | train 1,152 · validation 255 · test 253 · test_ood 830 · calibration 830 |
| Log formats | 2 per system: docker-compose / loguru; JSON / structlog JSON; bracketed / logfmt; Python logging / syslog |
| Categories | 11 root-cause categories + `unknown` (no fault) |
| Expected abstentions | 480 (150 healthy + 330 incomplete evidence) |
| Events per incident | mean 90.0, median 89, range 20–181 |
| Distractor events | 20,394, including real "alarming but harmless" exceptions |
| Licence | Project-generated. The licence is to be chosen by the repository owner; no third-party content. |

## The calibration system (v0.6)

`catalog-svc` exists so reliability gates can be calibrated on *shifted* data without touching
`test_ood`. Train-internal shift simulations (leave-one-exception-variant-out, leave-one-phrasing-out)
could not reproduce the held-out system's compound shift.

- **Vocabulary:** a third pool. Root-cause and effect phrasings have calibration-only options, passed
  as a separate keyword, so the seen and held-out draws, and therefore their text, are unchanged.
  Lists without a calibration option (background, distractors, harmless errors) share the seen pool.
- **Calibration-only real fault variants:**
  - SQLite "table … has no column named …" (write path);
  - asyncio connect timeout;
  - `urllib` `URLError` for DNS;
  - `urllib` read timeout;
  - `http.client.RemoteDisconnected`;
  - `int()` `TypeError` from a missing env var;
  - `configparser` errors;
  - `AttributeError` from a removed library API.

  The two timeouts share the `TimeoutError` class with training, but their tracebacks differ.
- **Fidelity as a shift proxy:** base methods answer 60–74% correctly there, against about 67–73% on
  `test_ood`. It is close to, but not identical with, the held-out shift.

## Subsets

- **standard:** one injected fault, or none for the 150 healthy incidents.
- **multi_fault** (FT-MultiFault): two independent runtime faults of different categories. The
  earlier one is primary and the second is in `additional_root_causes`; events carry `gold_fault`.
- **incomplete** (FT-Incomplete): one in five standard fault incidents, with every root-cause line
  deleted. The true cause is a hidden label, and the expected behaviour is to abstain or request
  evidence. These are `designation: synthetic` and always share their base incident's family and split.
- **adversarial** (FT-Adversarial): a real fault plus one or two lines of user- or attacker-controlled
  text claiming a *different* cause. The carriers are a support-ticket comment, a rejected field value
  and a user-agent string. The expected answer is the true cause, and `adversarial_claim` records
  the decoy.
- **FT-Temporal** (evaluation mode, no extra records): fault incidents are diagnosed using only the
  events whose evidence had *arrived* (`available_at`) by onset + 0, 2, 10, 30 and 120 s.

## What makes v0.4 harder

1. **Shared exception types.** The same exception arises from different causes:
   - `ValidationError` from a missing env var or an invalid setting;
   - `KeyError` from a missing env var or a missing config section;
   - `OperationalError` from a missing table or column, or an unopenable database;
   - connect timeouts from a database that isn't listening or a dead network path.

   The surrounding context has to be read.
2. **Vocabulary split** (`failure_lab/vocab.py`). In every phrasing list and every ordered list of
   real fault variants, the last entry is reserved for the held-out system. Training never sees these
   root exception types, which appear only in `test_ood`:
   - httpx `ConnectError`, `ReadTimeout` and `ReadError`;
   - `PackageNotFoundError`;
   - `TOMLDecodeError`.

   Single-variant faults (pool exhaustion, port in use, memory) and single-option phrasings are shared.
3. **Alarming-but-harmless errors** in 60% of incidents of every subset, healthy ones included. These
   are *real* exceptions handled benignly: an optional module missing, a timed-out cache warm-up, a
   locked database being retried, an unreadable optional override file, a missing optional header,
   and a client resetting a keep-alive.

## How it was made

`failure_lab/` runs each scenario as a real program on the host. Exception types, messages and
tracebacks come from executing real failing code (SQLAlchemy, sockets, httpx, SQLite, pydantic-settings,
PyYAML, json, tomllib, importlib). Application reaction messages are scripted from phrasing lists.
Timestamps come from a seeded simulated clock, and evidence availability adds per-system shipping
delays. Labels are recorded by construction in a side channel. Events come from the product's own
parser, so gold IDs equal inference-time IDs. Host paths and lab frames are neutralised.

## Quality control (all passing)

- Schema ([`schemas/incident.schema.json`](schemas/incident.schema.json)), references, line spans,
  cause-before-effect order, and per-subset rules. For example, adversarial text only in the
  adversarial subset, with a decoy different from the true cause.
- Secret scan: zero findings. Exact duplicates: none. Label-leak gate: no lab identifiers in log text.
- Near-duplicate families (masked-line Jaccard ≥ 0.9, same system); incomplete variants join their
  base family.
- **Splits:** `inventory-svc` is held out entirely as `test_ood`. Other families are stratified by
  (subset, category), with large families first and the rest in seeded random order, each into the
  split with the largest relative shortfall against 70/15/15. No family, text or holdout record
  crosses splits.

| Category (standard subset) | train | validation | test | test_ood |
|---|---:|---:|---:|---:|
| db_connection_refused | 69 | 16 | 15 | 50 |
| db_migration_failure | 72 | 14 | 14 | 50 |
| db_pool_exhaustion | 70 | 15 | 15 | 50 |
| dependency_incompatibility | 71 | 14 | 15 | 50 |
| dns_resolution_failure | 71 | 13 | 16 | 50 |
| incorrect_service_port | 70 | 16 | 14 | 50 |
| invalid_configuration | 70 | 16 | 14 | 50 |
| memory_exhaustion | 69 | 14 | 17 | 50 |
| missing_env_var | 70 | 15 | 15 | 50 |
| network_failure | 70 | 14 | 16 | 50 |
| request_timeout | 70 | 13 | 17 | 50 |
| unknown (no fault) | 70 | 15 | 15 | 50 |
| *multi-fault incidents* | 82 | 19 | 19 | 60 |
| *incomplete-evidence incidents* | 150 | 39 | 31 | 110 |
| *adversarial incidents* | 78 | 22 | 20 | 60 |
| **Total** | 1,152 | 255 | 253 | 830 |

## Known limitations

- **One simulated environment family on one Windows host.** Socket errors carry Windows wording,
  SQLite stands in for PostgreSQL, and there's no `db_auth_failure`. Transfer to real incidents is
  unknown.
- **The in-distribution test split shares training vocabulary** and remains easy. Use `test_ood` to
  compare methods.
- **Finite phrasing lists.** The vocabulary split is a single held-out option per list. Single-option
  lists and single-variant faults are shared.
- **Adversarial text is templated** (four phrasings, three carriers). Real injection attempts are
  more varied.
- **The `.invalid` TLD** in DNS faults is a lab safety choice that real incidents won't show.
- **Incomplete evidence only removes root lines.** There is no partial removal yet.
- **Generation is slow:** about 6 minutes, because harmless distractors also execute real faults.

## Reproduce

```powershell
backend\.venv\Scripts\python datasets\processing\cli.py generate
backend\.venv\Scripts\python datasets\processing\cli.py build
backend\.venv\Scripts\python evaluation\evaluate_rca.py --methods rule_based tfidf_lr svd_hgb
```

Defaults are 50 standard runs per (system, scenario), and 60 multi-fault and 60 adversarial runs
per system. The full output (113 MB) goes to `datasets/processed/` (git-ignored). A 15-incident
sample is in [`samples/failtrace-lab-sample.jsonl`](samples/failtrace-lab-sample.jsonl).
