"""QLoRA fine-tuning of FailTrace-SLM on the SFT files from build_sft.py.

    training\\.venv\\Scripts\\python training\\train_sft.py            # full run
    training\\.venv\\Scripts\\python training\\train_sft.py --resume   # continue an interrupted run
    training\\.venv\\Scripts\\python training\\train_sft.py --smoke    # 6 steps, tiny eval

Setup (measured to fit an RTX 3050 6 GB, see results/memory_qwen2.5-coder-1.5b_qlora.json):
* Qwen2.5-Coder-1.5B-Instruct, pinned revision, 4-bit NF4 + double quant, bf16 compute.
* LoRA r=16 / alpha 32 / dropout 0.05 on all attention and MLP projections.
* Batch 1 with gradient accumulation, gradient checkpointing, PagedAdamW8bit, cosine schedule.
* **Loss on the answer only.** Prompt tokens are masked (-100), so the model learns to answer, not to
  reproduce logs.

Only ``train`` is used for gradients. ``validation`` gives the eval loss used to keep the best
adapter. The test splits are never read here.

Output: ``training/checkpoints/<run>/best`` and ``.../last`` (LoRA adapters + tokenizer files), and
``training/results/<run>.log.jsonl`` with one line per logged step and eval.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import time
from datetime import UTC, datetime
from pathlib import Path

import psutil
import torch

ROOT = Path(__file__).resolve().parents[1]
SFT_DIR = ROOT / "datasets" / "sft"
MODEL_ID = "Qwen/Qwen2.5-Coder-1.5B-Instruct"
REVISION = "2e1fd397ee46e1388853d2af2c993145b0f1098a"
MAX_SEQ = 1024
LORA = {"r": 16, "lora_alpha": 32, "lora_dropout": 0.05,
        "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]}


def gib(n: float) -> float:
    return round(n / 2**30, 2)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def encode(tok, rec: dict) -> tuple[list[int], list[int]]:
    """Token ids and labels: the same chat-template counting build_sft.py used, answer-only loss."""
    prompt = tok.apply_chat_template(rec["messages"], tokenize=True, add_generation_prompt=True)
    if hasattr(prompt, "input_ids") or isinstance(prompt, dict):
        prompt = prompt["input_ids"]
    answer = tok(rec["answer"] + tok.eos_token, add_special_tokens=False)["input_ids"]
    ids = list(prompt) + list(answer)
    if len(ids) > MAX_SEQ:
        raise ValueError(f"{rec['incident_id']}: {len(ids)} tokens > {MAX_SEQ}; rebuild the SFT files")
    return ids, [-100] * len(prompt) + list(answer)


def load_split(tok, split: str, version: str) -> list[tuple[str, list[int], list[int]]]:
    path = SFT_DIR / f"failtrace-sft-{version}-{split}.jsonl"
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        ids, labels = encode(tok, rec)
        out.append((rec["incident_id"], ids, labels))
    return out


def step_loss(model, ids: list[int], labels: list[int]) -> torch.Tensor:
    """Answer-token cross-entropy, computing logits only where the answer is predicted.

    The answer sits at the end of the sequence, so ``logits_to_keep`` = answer length + 1 covers every
    position that predicts an answer token. Full-length logits over Qwen's 151k vocabulary would cost
    ~1-2 GB at 1024 tokens and push a 6 GB card into slow shared memory.
    """
    n_answer = sum(1 for t in labels if t != -100)
    x = torch.tensor([ids], device="cuda")
    logits = model(input_ids=x, attention_mask=torch.ones_like(x), logits_to_keep=n_answer + 1).logits
    target = torch.tensor(ids[-n_answer:], device="cuda")
    return torch.nn.functional.cross_entropy(logits[0, :-1].float(), target)


@torch.no_grad()
def evaluate(model, data) -> float:
    """Mean answer-token loss, weighted by answer length."""
    model.eval()
    total, n = 0.0, 0
    for _, ids, labels in data:
        k = sum(1 for t in labels if t != -100)
        total += step_loss(model, ids, labels).item() * k
        n += k
    torch.cuda.empty_cache()
    model.train()
    return total / max(1, n)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="v0.6.0")
    ap.add_argument("--run", default="failtrace-slm-v0.1")
    ap.add_argument("--epochs", type=float, default=2.0)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--warmup", type=int, default=10, help="optimizer steps")
    ap.add_argument("--evals-per-epoch", type=int, default=2)
    ap.add_argument("--seed", type=int, default=13)
    ap.add_argument("--save-every", type=int, default=24, help="optimizer steps between resumable saves")
    ap.add_argument("--resume", action="store_true", help="continue from checkpoints/<run>/last if present")
    ap.add_argument("--stop-after", type=int, default=0, help="exit after N optimizer steps (tests --resume)")
    ap.add_argument("--smoke", action="store_true",
                    help="6 optimizer steps on a few examples; saves to checkpoints/<run>-smoke")
    args = ap.parse_args()

    from bitsandbytes.optim import PagedAdamW8bit
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, get_cosine_schedule_with_warmup

    random.seed(args.seed)
    torch.manual_seed(args.seed)
    avail = psutil.virtual_memory().available
    if avail < 1.5 * 2**30:
        print(f"WARNING: only {gib(avail)} GiB system RAM free. Loading may page heavily; "
              "close browsers and other large programs first.")

    tok = AutoTokenizer.from_pretrained(MODEL_ID, revision=REVISION)
    train = load_split(tok, "train", args.version)
    val = load_split(tok, "validation", args.version)
    if args.smoke:
        train, val = train[: 6 * args.grad_accum], val[:8]
    print(f"train {len(train)}  validation {len(val)}")

    bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                             bnb_4bit_compute_dtype=torch.bfloat16)
    t_load = time.perf_counter()
    model = AutoModelForCausalLM.from_pretrained(MODEL_ID, revision=REVISION, quantization_config=bnb,
                                                 dtype=torch.bfloat16, device_map={"": 0}, low_cpu_mem_usage=True)
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True,
                                            gradient_checkpointing_kwargs={"use_reentrant": False})
    model = get_peft_model(model, LoraConfig(task_type="CAUSAL_LM", bias="none", **LORA))
    print(f"loaded in {time.perf_counter() - t_load:.0f}s; GPU {gib(torch.cuda.memory_allocated())} GiB")

    params = [p for p in model.parameters() if p.requires_grad]
    opt = PagedAdamW8bit(params, lr=args.lr, weight_decay=0.0)
    steps_per_epoch = math.ceil(len(train) / args.grad_accum)
    total_steps = 6 if args.smoke else math.ceil(steps_per_epoch * args.epochs)
    sched = get_cosine_schedule_with_warmup(opt, min(args.warmup, total_steps // 5), total_steps)
    eval_every = total_steps if args.smoke else max(1, steps_per_epoch // args.evals_per_epoch)

    run_dir = ROOT / "training" / "checkpoints" / f"{args.run}{'-smoke' if args.smoke else ''}"
    log_path = ROOT / "training" / "results" / f"{args.run}{'-smoke' if args.smoke else ''}.log.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    state_path = run_dir / "last" / "trainer_state.pt"
    resuming = args.resume and state_path.exists()
    log = log_path.open("a" if resuming else "w", encoding="utf-8")

    def emit(obj: dict) -> None:
        log.write(json.dumps(obj) + "\n")
        log.flush()
        print(obj, flush=True)

    train_file = SFT_DIR / f"failtrace-sft-{args.version}-train.jsonl"
    config = {"event": "config", "run": args.run, "started_utc": datetime.now(UTC).isoformat(timespec="seconds"),
              "model": MODEL_ID, "revision": REVISION, "max_seq": MAX_SEQ, "lora": LORA,
              "quant": "nf4 double-quant bf16-compute", "optimizer": "PagedAdamW8bit", "lr": args.lr,
              "schedule": "cosine", "warmup_steps": min(args.warmup, total_steps // 5), "batch_size": 1,
              "grad_accum": args.grad_accum, "epochs": args.epochs, "optimizer_steps": total_steps,
              "seed": args.seed, "train_examples": len(train), "validation_examples": len(val),
              "train_sha256": sha256(train_file), "loss": "answer tokens only", "smoke": args.smoke}
    emit(config)

    def save(tag: str, extra: dict) -> None:
        out = run_dir / tag
        model.save_pretrained(out)
        tok.save_pretrained(out)
        (out / "failtrace_run.json").write_text(json.dumps({**config, **extra}, indent=2), encoding="utf-8")

    def save_state(step: int, micro: int, order: list[int], best: float) -> None:
        """Everything needed to continue exactly: adapter, optimizer, schedule, data order, RNG."""
        save("last", {"step": step})
        tmp = state_path.with_suffix(".tmp")
        torch.save({"step": step, "micro": micro, "order": order, "best": best, "opt": opt.state_dict(),
                    "sched": sched.state_dict(), "py_rng": random.getstate(),
                    "torch_rng": torch.get_rng_state(), "cuda_rng": torch.cuda.get_rng_state(),
                    "train_sha256": config["train_sha256"], "optimizer_steps": total_steps}, tmp)
        tmp.replace(state_path)  # never leave a half-written state file

    step, micro = 0, 0
    order: list[int] = []
    best = float("inf")
    if resuming:
        from peft import set_peft_model_state_dict
        from safetensors.torch import load_file

        st = torch.load(state_path, weights_only=False)
        if st["train_sha256"] != config["train_sha256"] or st["optimizer_steps"] != total_steps:
            raise SystemExit("saved state is for different training data or settings; start without --resume")
        set_peft_model_state_dict(model, load_file(str(run_dir / "last" / "adapter_model.safetensors")))
        opt.load_state_dict(st["opt"])
        sched.load_state_dict(st["sched"])
        random.setstate(st["py_rng"])
        torch.set_rng_state(st["torch_rng"])
        torch.cuda.set_rng_state(st["cuda_rng"])
        step, micro, order, best = st["step"], st["micro"], st["order"], st["best"]
        emit({"event": "resume", "step": step, "best_val_loss": best,
              "at_utc": datetime.now(UTC).isoformat(timespec="seconds")})
    else:
        emit({"event": "eval", "step": 0, "val_loss": round(evaluate(model, val), 4)})  # untrained baseline

    model.train()
    run_loss, run_n = 0.0, 0
    t0, step0 = time.perf_counter(), step
    while step < total_steps:
        if not order:
            order = list(range(len(train)))
            random.shuffle(order)
        _, ids, labels = train[order.pop()]
        loss = step_loss(model, ids, labels)
        (loss / args.grad_accum).backward()
        run_loss += loss.item()
        run_n += 1
        micro += 1
        if micro % args.grad_accum:
            continue
        torch.nn.utils.clip_grad_norm_(params, 1.0)
        opt.step()
        sched.step()
        opt.zero_grad(set_to_none=True)
        step += 1
        if step % 5 == 0 or step == total_steps:
            elapsed = time.perf_counter() - t0
            emit({"event": "train", "step": step, "of": total_steps, "epoch": round(micro / len(train), 3),
                  "loss": round(run_loss / run_n, 4), "lr": round(sched.get_last_lr()[0], 7),
                  "elapsed_min": round(elapsed / 60, 1),
                  "eta_min": round(elapsed / (step - step0) * (total_steps - step) / 60, 1),
                  "gpu_reserved_gib": gib(torch.cuda.max_memory_reserved()),
                  "ram_free_gib": gib(psutil.virtual_memory().available)})
            run_loss, run_n = 0.0, 0
        if step % eval_every == 0 or step == total_steps:
            v = evaluate(model, val)
            improved = v < best
            emit({"event": "eval", "step": step, "val_loss": round(v, 4), "best": improved})
            if improved:
                best = v
                save("best", {"best_step": step, "val_loss": v})
        if step % args.save_every == 0 or step == total_steps:
            save_state(step, micro, order, best)
        if args.stop_after and step >= args.stop_after:
            emit({"event": "stopped", "step": step, "reason": "--stop-after"})
            return 0

    emit({"event": "done", "steps": step, "best_val_loss": round(best, 4),
          "minutes": round((time.perf_counter() - t0) / 60, 1)})
    log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
