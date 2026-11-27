"""Measure whether QLoRA fine-tuning (and 4-bit inference) of the base model fits this machine.

    training\\.venv\\Scripts\\python training\\measure_memory.py

Loads Qwen2.5-Coder-1.5B-Instruct in 4-bit NF4 (pinned revision), attaches LoRA adapters, and runs a
few real optimizer steps on synthetic token sequences at several lengths. For each length it records
peak GPU memory (allocated and reserved), peak process RAM, lowest free system RAM, and step time.
Then it times greedy generation from a long prompt (the shape of a product investigation).

Synthetic tokens are enough here: memory and speed depend on sequence length, not content. No
training data is read and nothing is saved except the JSON report.
"""

from __future__ import annotations

import json
import platform
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import psutil
import torch

MODEL_ID = "Qwen/Qwen2.5-Coder-1.5B-Instruct"
REVISION = "2e1fd397ee46e1388853d2af2c993145b0f1098a"  # pinned; Apache-2.0
SEQ_LENS = (512, 1024, 2048)
STEPS = 3
LORA = {"r": 16, "lora_alpha": 32, "lora_dropout": 0.05,
        "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]}
OUT = Path(__file__).resolve().parent / "results" / "memory_qwen2.5-coder-1.5b_qlora.json"


class RamMonitor:
    """Samples this process's RSS and the system's available RAM every 50 ms."""

    def __init__(self) -> None:
        self.proc = psutil.Process()
        self.peak_rss = 0
        self.min_available = psutil.virtual_memory().available
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            self.peak_rss = max(self.peak_rss, self.proc.memory_info().rss)
            self.min_available = min(self.min_available, psutil.virtual_memory().available)
            time.sleep(0.05)

    def __enter__(self) -> RamMonitor:
        self._t.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._t.join()


def gib(n: float) -> float:
    return round(n / 2**30, 2)


def main() -> int:
    from bitsandbytes.optim import PagedAdamW8bit
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    vm = psutil.virtual_memory()
    report: dict = {
        "run_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": MODEL_ID, "revision": REVISION,
        "machine": {"gpu": torch.cuda.get_device_name(0),
                    "gpu_total_gib": gib(torch.cuda.get_device_properties(0).total_memory),
                    "ram_total_gib": gib(vm.total), "ram_available_at_start_gib": gib(vm.available),
                    "python": platform.python_version(), "torch": torch.__version__},
        "config": {"quant": "nf4, double quant, bf16 compute", "lora": LORA, "batch_size": 1,
                   "gradient_checkpointing": True, "optimizer": "PagedAdamW8bit lr 2e-4", "steps": STEPS},
        "load": {}, "training": [], "inference": {},
    }

    bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                             bnb_4bit_compute_dtype=torch.bfloat16)
    t0 = time.perf_counter()
    with RamMonitor() as ram:
        tok = AutoTokenizer.from_pretrained(MODEL_ID, revision=REVISION)
        model = AutoModelForCausalLM.from_pretrained(MODEL_ID, revision=REVISION, quantization_config=bnb,
                                                     dtype=torch.bfloat16, device_map={"": 0},
                                                     low_cpu_mem_usage=True)
    report["load"] = {"seconds": round(time.perf_counter() - t0, 1),
                      "gpu_allocated_gib": gib(torch.cuda.memory_allocated()),
                      "peak_process_ram_gib": gib(ram.peak_rss), "min_system_available_gib": gib(ram.min_available)}
    print("load:", report["load"])

    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True,
                                            gradient_checkpointing_kwargs={"use_reentrant": False})
    model = get_peft_model(model, LoraConfig(task_type="CAUSAL_LM", bias="none", **LORA))
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    report["config"]["trainable_params"] = trainable
    report["config"]["total_params_reported"] = total
    print(f"trainable params {trainable:,} of {total:,}")
    opt = PagedAdamW8bit([p for p in model.parameters() if p.requires_grad], lr=2e-4)

    model.train()
    vocab = model.config.vocab_size
    for seq in SEQ_LENS:
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()
        entry: dict = {"seq_len": seq}
        try:
            with RamMonitor() as ram:
                times = []
                for _ in range(STEPS):
                    ids = torch.randint(100, vocab - 100, (1, seq), device="cuda")
                    torch.cuda.synchronize()
                    s = time.perf_counter()
                    loss = model(input_ids=ids, labels=ids).loss
                    loss.backward()
                    opt.step()
                    opt.zero_grad(set_to_none=True)
                    torch.cuda.synchronize()
                    times.append(time.perf_counter() - s)
            entry.update({"ok": True, "loss_finite": bool(torch.isfinite(loss).item()),
                          "peak_gpu_allocated_gib": gib(torch.cuda.max_memory_allocated()),
                          "peak_gpu_reserved_gib": gib(torch.cuda.max_memory_reserved()),
                          "peak_process_ram_gib": gib(ram.peak_rss),
                          "min_system_available_gib": gib(ram.min_available),
                          "step_seconds_first": round(times[0], 2),
                          "step_seconds_steady": round(sum(times[1:]) / max(1, len(times) - 1), 2)})
        except torch.OutOfMemoryError as exc:
            entry.update({"ok": False, "error": f"CUDA out of memory: {str(exc)[:200]}"})
            opt.zero_grad(set_to_none=True)
        print("train:", entry)
        report["training"].append(entry)

    # Inference: greedy decoding from a ~1500-token prompt, the shape of a product investigation.
    model.eval()
    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()
    prompt = torch.randint(100, vocab - 100, (1, 1500), device="cuda")
    new_tokens = 256
    with torch.no_grad(), RamMonitor() as ram:
        torch.cuda.synchronize()
        s = time.perf_counter()
        out = model.generate(input_ids=prompt, attention_mask=torch.ones_like(prompt), max_new_tokens=new_tokens,
                             min_new_tokens=new_tokens, do_sample=False, pad_token_id=tok.eos_token_id,
                             use_cache=True)
        torch.cuda.synchronize()
        elapsed = time.perf_counter() - s
    generated = out.shape[1] - prompt.shape[1]
    report["inference"] = {"prompt_tokens": 1500, "generated_tokens": int(generated), "seconds": round(elapsed, 2),
                           "tokens_per_second": round(generated / elapsed, 1),
                           "peak_gpu_allocated_gib": gib(torch.cuda.max_memory_allocated()),
                           "peak_process_ram_gib": gib(ram.peak_rss), "note": "with LoRA adapters attached, unmerged"}
    print("inference:", report["inference"])

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"-> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
