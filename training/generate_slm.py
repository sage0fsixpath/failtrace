"""Generate FailTrace-SLM answers for an SFT prompt file (stage 1 of the SLM evaluation).

    training\\.venv\\Scripts\\python training\\generate_slm.py --split validation --tag ft-v0.1 \\
        --adapter training\\checkpoints\\failtrace-slm-v0.1\\best
    training\\.venv\\Scripts\\python training\\generate_slm.py --split validation --tag base   # untrained

Reads only the ``messages`` of each line (``answer`` is ignored even where present), decodes greedily
and appends one JSON line per incident to ``evaluation/results/generations/<tag>_<split>.jsonl``.
Re-running skips incidents already generated, so an interrupted run just continues. Scoring is
done separately by ``evaluation/evaluate_slm.py`` (backend environment), which has the labels.

Batches are length-sorted with left padding; ``--batch 1`` reproduces the product's one-at-a-time
condition and gives a true per-incident latency.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.inference.slm_prompt import cause_probabilities  # noqa: E402  (shared with the server)

SFT_DIR = ROOT / "datasets" / "sft"
OUT_DIR = ROOT / "evaluation" / "results" / "generations"
MODEL_ID = "Qwen/Qwen2.5-Coder-1.5B-Instruct"
REVISION = "2e1fd397ee46e1388853d2af2c993145b0f1098a"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", required=True)
    ap.add_argument("--tag", required=True, help="name for the output file, e.g. ft-v0.1 or base")
    ap.add_argument("--adapter", type=Path, help="LoRA adapter directory; omit for the untrained base model")
    ap.add_argument("--version", default="v0.6.0")
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--max-new-tokens", type=int, default=160)
    ap.add_argument("--limit", type=int, default=0, help="only the first N incidents")
    args = ap.parse_args()

    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    src = SFT_DIR / f"failtrace-sft-{args.version}-{args.split}.jsonl"
    rows = [json.loads(line) for line in src.read_text(encoding="utf-8").splitlines()]
    if args.limit:
        rows = rows[: args.limit]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / f"{args.tag}_{args.split}.jsonl"
    done = set()
    if out_path.exists():
        done = {json.loads(line)["incident_id"] for line in out_path.read_text(encoding="utf-8").splitlines() if line}
    todo = [r for r in rows if r["incident_id"] not in done]
    print(f"{len(rows)} prompts, {len(done)} already generated, {len(todo)} to go")

    adapter_sha = None
    if args.adapter:
        adapter_sha = hashlib.sha256((args.adapter / "adapter_model.safetensors").read_bytes()).hexdigest()
    meta = {"tag": args.tag, "split": args.split, "prompts_file": src.name,
            "prompts_sha256": hashlib.sha256(src.read_bytes()).hexdigest(), "model": MODEL_ID, "revision": REVISION,
            "adapter": str(args.adapter) if args.adapter else None, "adapter_sha256": adapter_sha,
            "quant": "nf4 double-quant bf16-compute", "decoding": "greedy", "max_new_tokens": args.max_new_tokens,
            "batch": args.batch, "started_utc": datetime.now(UTC).isoformat(timespec="seconds")}
    meta_path = out_path.with_suffix(".meta.json")
    if meta_path.exists():
        old = json.loads(meta_path.read_text(encoding="utf-8"))
        for k in ("prompts_sha256", "adapter_sha256", "revision", "max_new_tokens"):
            if old.get(k) != meta[k]:
                raise SystemExit(f"{out_path.name} was made with a different {k}; use a new --tag")
    else:
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    if not todo:
        return 0

    tok = AutoTokenizer.from_pretrained(MODEL_ID, revision=REVISION)
    tok.padding_side = "left"
    bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                             bnb_4bit_compute_dtype=torch.bfloat16)
    model = AutoModelForCausalLM.from_pretrained(MODEL_ID, revision=REVISION, quantization_config=bnb,
                                                 dtype=torch.bfloat16, device_map={"": 0}, low_cpu_mem_usage=True)
    if args.adapter:
        from peft import PeftModel

        model = PeftModel.from_pretrained(model, args.adapter)
    model.eval()

    texts = [tok.apply_chat_template(r["messages"], tokenize=False, add_generation_prompt=True) for r in todo]
    order = sorted(range(len(todo)), key=lambda i: len(texts[i]))
    t_start, n_done = time.perf_counter(), 0
    with out_path.open("a", encoding="utf-8") as out:
        for b in range(0, len(order), args.batch):
            idx = order[b: b + args.batch]
            enc = tok([texts[i] for i in idx], return_tensors="pt", padding=True, add_special_tokens=False).to("cuda")
            torch.cuda.synchronize()
            t = time.perf_counter()
            with torch.no_grad():
                gen = model.generate(**enc, max_new_tokens=args.max_new_tokens, do_sample=False,
                                     pad_token_id=tok.pad_token_id or tok.eos_token_id, eos_token_id=tok.eos_token_id,
                                     return_dict_in_generate=True, output_scores=True)
            torch.cuda.synchronize()
            secs = time.perf_counter() - t
            new = gen.sequences[:, enc["input_ids"].shape[1]:]
            # log-probability of each chosen token, per row: (steps, batch)
            step_lp = torch.stack([torch.log_softmax(s.float(), dim=-1).gather(1, new[:, k:k + 1]).squeeze(1)
                                   for k, s in enumerate(gen.scores)]).cpu()
            for j, i in enumerate(idx):
                ids = new[j].tolist()
                finished = tok.eos_token_id in ids
                if finished:
                    ids = ids[: ids.index(tok.eos_token_id)]  # padding only ever follows eos
                text =tok.decode(ids, skip_special_tokens=True)
                probs = cause_probabilities([tok.decode([x]) for x in ids], step_lp[: len(ids), j].tolist(), text)
                out.write(json.dumps({"incident_id": todo[i]["incident_id"], "split": args.split,
                                      "text": text, "cause_probs": probs,
                                      "prompt_tokens": int(enc["attention_mask"][j].sum()), "new_tokens": len(ids),
                                      "finished": finished, "batch_seconds": round(secs, 3),
                                      "batch_size": len(idx)}) + "\n")
            out.flush()
            n_done += len(idx)
            el = time.perf_counter() - t_start
            print(f"{n_done}/{len(todo)}  {el / 60:.1f} min  eta {el / n_done * (len(todo) - n_done) / 60:.1f} min",
                  flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
