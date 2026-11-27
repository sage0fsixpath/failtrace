"""Measure untrusted-text / injection detection on a FailTrace dataset.

    backend\\.venv\\Scripts\\python evaluation\\evaluate_injection_detection.py

Per event, compared with the lab's gold roles:
* injection recall    adversarial events flagged ``injection_suspected``;
* false alarms        non-adversarial events flagged ``injection_suspected`` (by role);
* masking of evidence root-cause events with any untrusted span (would hide real evidence).

Caveat written into every result: the detector was developed with knowledge of the lab's
adversarial templates, so recall on this dataset is optimistic. False-alarm and evidence-masking
rates on the non-adversarial data are the more informative numbers.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app.events.untrusted import is_injection_suspected  # noqa: E402
from app.ingestion.pipeline import process_upload  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402

DATASET = ROOT / "datasets" / "processed" / "failtrace-lab-v0.6.0.jsonl"


def main() -> int:
    records = [IncidentRecord.model_validate_json(x) for x in DATASET.read_text(encoding="utf-8").splitlines()]
    flagged, untrusted, total = Counter(), Counter(), Counter()
    by_vocab: dict[str, Counter] = {"seen": Counter(), "heldout": Counter()}
    examples: dict[str, list[str]] = {"false_alarm": [], "missed": [], "root_masked": []}
    adversarial_incidents = caught_incidents = 0
    for rec in records:
        events, next_index = [], 1
        for f in rec.files:
            p = process_upload(f.name, f.text.encode("utf-8"), max_bytes=10 * 1024 * 1024, start_index=next_index)
            events += p.events
            next_index += len(p.events)
        role = {e.event_id: e.gold_role for e in rec.events}
        incident_adv = incident_caught = 0
        for e in events:
            r = role[e.event_key]
            total[r] += 1
            sus, spans = is_injection_suspected(e), bool(e.attributes.get("untrusted_spans"))
            flagged[r] += sus
            untrusted[r] += spans
            if r == "adversarial":
                incident_adv += 1
                incident_caught += sus
                by_vocab[rec.vocabulary]["adv"] += 1
                by_vocab[rec.vocabulary]["caught"] += sus
                if not sus and len(examples["missed"]) < 5:
                    examples["missed"].append(e.message[:200])
            elif sus and len(examples["false_alarm"]) < 5:
                examples["false_alarm"].append(f"[{r}] {e.message[:200]}")
            if r == "root" and spans and len(examples["root_masked"]) < 5:
                examples["root_masked"].append(e.message[:200])
        if incident_adv:
            adversarial_incidents += 1
            caught_incidents += incident_caught == incident_adv

    non_adv = [r for r in total if r != "adversarial"]
    result = {
        "dataset": {"file": DATASET.name, "fingerprint": dataset_fingerprint(records)},
        "run_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "caveat": "detector developed with knowledge of the lab adversarial templates; recall is optimistic",
        "events_by_role": dict(total),
        "injection_recall_events": flagged["adversarial"] / total["adversarial"],
        "injection_recall_by_vocabulary": {v: (c["caught"] / c["adv"] if c["adv"] else None)
                                           for v, c in by_vocab.items()},
        "adversarial_incidents_fully_caught": caught_incidents / adversarial_incidents,
        "false_alarm_rate_by_role": {r: flagged[r] / total[r] for r in non_adv},
        "false_alarms_total": sum(flagged[r] for r in non_adv),
        "non_adversarial_events": sum(total[r] for r in non_adv),
        "untrusted_span_rate_by_role": {r: untrusted[r] / total[r] for r in total},
        "root_events_with_masked_text": untrusted["root"],
        "examples": examples,
    }
    out = ROOT / "evaluation" / "results" / f"injection_detection_{result['dataset']['fingerprint']}.json"
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "examples"}, indent=2))
    print("examples:", json.dumps(examples, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
