"""Build supervised fine-tuning (SFT) files for FailTrace-SLM from a FailTrace-Lab dataset.

    training\\.venv\\Scripts\\python training\\build_sft.py

For every incident the product pipeline parses the logs and selects bounded evidence (exactly as in
evaluation), and ``app.inference.slm_prompt`` renders it, the same renderer the product will use.
The Qwen chat template and tokenizer then measure real token counts. A prompt is re-rendered with a
smaller character budget until prompt + answer fit ``MAX_SEQ`` tokens (1024, the length measured to
fit this machine's GPU).

Answers (targets) come from the dataset's gold annotations:
* fault incidents: the primary cause and any independent second cause, each citing its gold
  supporting events *that appear in the prompt*. Alternatives are the annotated plausible
  alternatives;
* abstain incidents (healthy, or root evidence removed): ``abstain: true``, alternatives, and the
  evidence kinds to collect.

A fault incident whose gold evidence is absent from the prompt can't be answered with a citation.
It is left out of the training file and counted, rather than teaching the model to cite nothing.

Only ``train`` and ``validation`` files contain answers. ``test``, ``test_ood`` and ``calibration``
files hold prompts only, so no evaluation label is ever written next to a prompt.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app.inference.slm_prompt import (  # noqa: E402
    CATEGORIES,
    EVIDENCE_KINDS,
    PROMPT_VERSION,
    format_answer,
    render_prompt,
)
from baselines.pipeline import build_view  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402

DATASET = ROOT / "datasets" / "processed" / "failtrace-lab-v0.6.0.jsonl"
OUT_DIR = ROOT / "datasets" / "sft"
MODEL_ID = "Qwen/Qwen2.5-Coder-1.5B-Instruct"
REVISION = "2e1fd397ee46e1388853d2af2c993145b0f1098a"
MAX_SEQ = 1024
START_CHARS = 2600
LABELLED_SPLITS = ("train", "validation")


def gold_answer(rec: IncidentRecord, shown: tuple[str, ...]) -> tuple[str | None, str]:
    """(answer, status). answer is None when the incident can't be answered with a citation."""
    visible = set(shown)
    alternatives = [a for a in rec.alternative_hypotheses if a in CATEGORIES]
    if rec.abstain:
        missing = [c.artifact for c in rec.missing_evidence_candidates if c.artifact in EVIDENCE_KINDS]
        return format_answer(abstain=True, causes=[], alternatives=alternatives, missing=missing), "abstain"
    causes = [(rec.root_cause_category, sorted(k for k in rec.supporting_evidence if k in visible))]
    causes += [(a.category, sorted(k for k in a.supporting_evidence if k in visible))
               for a in rec.additional_root_causes]
    if not causes[0][1]:
        return None, "primary_evidence_not_in_prompt"
    causes = [c for c in causes if c[1]]  # a second cause without visible evidence isn't claimed
    cited = {c for c, _ in causes}
    status = "answer" if len(causes) == len(rec.additional_root_causes) + 1 else "second_cause_not_in_prompt"
    return format_answer(abstain=False, causes=causes, alternatives=[a for a in alternatives if a not in cited]), status


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", type=Path, default=DATASET)
    ap.add_argument("--max-seq", type=int, default=MAX_SEQ)
    ap.add_argument("--limit", type=int, default=0, help="only the first N incidents (smoke test)")
    args = ap.parse_args()

    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained(MODEL_ID, revision=REVISION)

    def count(messages: list[dict], answer: str | None) -> tuple[int, int]:
        prompt_ids = tok.apply_chat_template(messages, tokenize=True, add_generation_prompt=True)
        if hasattr(prompt_ids, "input_ids"):  # transformers 5 may return a BatchEncoding
            prompt_ids = prompt_ids["input_ids"]
        answer_n = len(tok(answer + tok.eos_token, add_special_tokens=False)["input_ids"]) if answer else 0
        return len(prompt_ids), answer_n

    lines = args.dataset.read_text(encoding="utf-8").splitlines()
    records = [IncidentRecord.model_validate_json(x) for x in lines]
    fingerprint = dataset_fingerprint(records)
    if args.limit:
        records = records[: args.limit]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stem = f"failtrace-sft-{args.dataset.stem.removeprefix('failtrace-lab-')}"
    handles = {}
    stats: dict[str, dict] = {}
    for rec in records:
        split = rec.split or "unsplit"
        view = build_view(rec)
        labelled = split in LABELLED_SPLITS
        budget = START_CHARS
        while True:
            prompt = render_prompt(view.shown, environment=rec.environment, line_counts=view.line_counts,
                                   max_chars=budget)
            answer, status = gold_answer(rec, prompt.shown_keys)
            n_prompt, n_answer = count(prompt.messages(), answer if labelled else None)
            # Reserve room for an answer on unlabelled splits too, so serving matches training.
            needed = n_prompt + (n_answer if labelled else 120)
            if needed <= args.max_seq or budget < 400:
                break
            budget = int(budget * 0.85)

        s = stats.setdefault(split, {"incidents": 0, "written": 0, "status": Counter(), "prompt_tokens": [],
                                     "answer_tokens": [], "omitted_events": 0, "re_rendered": 0,
                                     "over_max_seq": 0, "subset": Counter()})
        s["incidents"] += 1
        s["status"][status if labelled else "prompt_only"] += 1
        s["prompt_tokens"].append(n_prompt)
        s["omitted_events"] += prompt.omitted > 0
        s["re_rendered"] += budget != START_CHARS
        s["over_max_seq"] += needed > args.max_seq
        if labelled and answer is None:
            continue
        if needed > args.max_seq:
            continue
        if labelled:
            s["answer_tokens"].append(n_answer)
        s["written"] += 1
        s["subset"][rec.subset] += 1
        row = {"incident_id": rec.incident_id, "family_id": rec.family_id, "split": split, "subset": rec.subset,
               "system": rec.system, "prompt_version": PROMPT_VERSION, "messages": prompt.messages(),
               "omitted_events": prompt.omitted, "prompt_tokens": n_prompt}
        if labelled:
            row["answer"] = answer
            row["answer_tokens"] = n_answer
        if split not in handles:
            handles[split] = (OUT_DIR / f"{stem}-{split}.jsonl").open("w", encoding="utf-8", newline="\n")
        handles[split].write(json.dumps(row, ensure_ascii=False) + "\n")
    for h in handles.values():
        h.close()

    def dist(xs: list[int]) -> dict:
        if not xs:
            return {}
        xs = sorted(xs)
        return {"min": xs[0], "median": int(statistics.median(xs)), "p95": xs[int(0.95 * (len(xs) - 1))],
                "max": xs[-1]}

    manifest = {
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "dataset": {"file": args.dataset.name, "fingerprint": fingerprint},
        "prompt_version": PROMPT_VERSION, "tokenizer": {"model": MODEL_ID, "revision": REVISION},
        "max_seq": args.max_seq, "labelled_splits": list(LABELLED_SPLITS),
        "files": {}, "splits": {},
    }
    for split, s in sorted(stats.items()):
        path = OUT_DIR / f"{stem}-{split}.jsonl"
        if path.exists():
            manifest["files"][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        manifest["splits"][split] = {
            "incidents": s["incidents"], "written": s["written"], "status": dict(s["status"]),
            "subset_written": dict(s["subset"]), "prompt_tokens": dist(s["prompt_tokens"]),
            "answer_tokens": dist(s["answer_tokens"]), "incidents_with_omitted_events": s["omitted_events"],
            "re_rendered_to_fit": s["re_rendered"], "over_max_seq_dropped": s["over_max_seq"],
        }
        print(f"{split:12s} written {s['written']}/{s['incidents']}  status {dict(s['status'])}  "
              f"prompt tokens {dist(s['prompt_tokens'])}  answer {dist(s['answer_tokens'])}  "
              f"trimmed {s['omitted_events']}  re-rendered {s['re_rendered']}  over {s['over_max_seq']}")
    (OUT_DIR / f"{stem}.manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"-> {OUT_DIR.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
