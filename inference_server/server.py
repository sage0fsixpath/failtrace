"""Local FailTrace-SLM inference server (runs in the training environment, which has PyTorch + CUDA).

    training\\.venv\\Scripts\\python inference_server\\server.py \\
        --adapter training\\checkpoints\\failtrace-slm-v0.1\\best

The backend (Python 3.14, no PyTorch) calls it over HTTP. It is deliberately small:

* Binds to **127.0.0.1 only**, refuses non-loopback binds, so it is never exposed on the network.
* Two endpoints. ``GET /health`` gives the model identity (base revision, adapter hash, prompt
  version). ``POST /generate`` takes ``{"messages": [...], "max_new_tokens": n}`` and returns the
  greedy completion.
* It generates text only. It executes nothing and reads no files after start-up. Requests are
  size-limited and validated, and one request runs on the GPU at a time.
* Optional shared token: if ``FAILTRACE_SLM_TOKEN`` is set, requests need the
  ``Authorization: Bearer <token>`` header.

The prompt itself is built by the backend (``app.inference.slm_prompt``), the same renderer used
for training.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.inference.slm_prompt import PROMPT_VERSION, cause_probabilities  # noqa: E402  (shared with backend)

MODEL_ID = "Qwen/Qwen2.5-Coder-1.5B-Instruct"
REVISION = "2e1fd397ee46e1388853d2af2c993145b0f1098a"
MAX_BODY = 256 * 1024
MAX_NEW_TOKENS = 200
MAX_PROMPT_TOKENS = 1100  # trained at 1024 total; a little headroom, then refuse


class Model:
    def __init__(self, adapter: Path | None) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(MODEL_ID, revision=REVISION)
        bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                                 bnb_4bit_compute_dtype=torch.bfloat16)
        model = AutoModelForCausalLM.from_pretrained(MODEL_ID, revision=REVISION, quantization_config=bnb,
                                                     dtype=torch.bfloat16, device_map={"": 0}, low_cpu_mem_usage=True)
        self.adapter_sha256 = None
        self.adapter_name = None
        if adapter:
            from peft import PeftModel

            model = PeftModel.from_pretrained(model, adapter)
            self.adapter_sha256 = hashlib.sha256((adapter / "adapter_model.safetensors").read_bytes()).hexdigest()
            self.adapter_name = adapter.parent.name if adapter.name in ("best", "last") else adapter.name
        model.eval()
        self.model = model
        self.lock = threading.Lock()

    def identity(self) -> dict:
        return {"base_model": MODEL_ID, "revision": REVISION, "adapter": self.adapter_name,
                "adapter_sha256": self.adapter_sha256, "prompt_version": PROMPT_VERSION,
                "quantization": "nf4", "decoding": "greedy"}

    def generate(self, messages: list[dict], max_new_tokens: int) -> dict:
        torch = self.torch
        ids = self.tok.apply_chat_template(messages, tokenize=True, add_generation_prompt=True, return_tensors="pt")
        if hasattr(ids, "input_ids") or isinstance(ids, dict):
            ids = ids["input_ids"]
        if ids.shape[1] > MAX_PROMPT_TOKENS:
            raise ValueError(f"prompt is {ids.shape[1]} tokens; the model was trained on at most {MAX_PROMPT_TOKENS}")
        ids = ids.to("cuda")
        with self.lock, torch.no_grad():
            t = time.perf_counter()
            out = self.model.generate(input_ids=ids, attention_mask=torch.ones_like(ids),
                                      max_new_tokens=max_new_tokens, do_sample=False,
                                      pad_token_id=self.tok.pad_token_id or self.tok.eos_token_id,
                                      eos_token_id=self.tok.eos_token_id,
                                      return_dict_in_generate=True, output_scores=True)
            secs = time.perf_counter() - t
        new = out.sequences[0, ids.shape[1]:].tolist()
        lps = [torch.log_softmax(s[0].float(), dim=-1)[tok_id].item()
               for s, tok_id in zip(out.scores, new, strict=False)]
        finished = self.tok.eos_token_id in new
        if finished:
            cut = new.index(self.tok.eos_token_id)
            new, lps = new[:cut], lps[:cut]
        text = self.tok.decode(new, skip_special_tokens=True)
        probs = cause_probabilities([self.tok.decode([x]) for x in new], lps, text)
        return {"text": text, "cause_probs": probs, "prompt_tokens": int(ids.shape[1]),
                "new_tokens": len(new), "finished": finished, "seconds": round(secs, 3)}


def validate(body: object) -> tuple[list[dict], int]:
    if not isinstance(body, dict):
        raise ValueError("body must be a JSON object")
    msgs = body.get("messages")
    if not isinstance(msgs, list) or not 1 <= len(msgs) <= 4:
        raise ValueError("messages must be a list of 1-4 items")
    clean = []
    for m in msgs:
        if not (isinstance(m, dict) and m.get("role") in ("system", "user") and isinstance(m.get("content"), str)):
            raise ValueError("each message needs role system|user and string content")
        clean.append({"role": m["role"], "content": m["content"]})
    n = body.get("max_new_tokens", 160)
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_NEW_TOKENS:
        raise ValueError(f"max_new_tokens must be an integer 1-{MAX_NEW_TOKENS}")
    return clean, n


def make_handler(model: Model, token: str | None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "failtrace-slm"
        sys_version = ""

        def _send(self, code: int, obj: dict) -> None:
            data = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorised(self) -> bool:
            if not token:
                return True
            got = self.headers.get("Authorization", "")
            return hmac.compare_digest(got, f"Bearer {token}")

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            if self.path != "/health":
                return self._send(404, {"error": "not found"})
            if not self._authorised():
                return self._send(401, {"error": "unauthorised"})
            self._send(200, {"status": "ok", **model.identity()})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/generate":
                return self._send(404, {"error": "not found"})
            if not self._authorised():
                return self._send(401, {"error": "unauthorised"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if not 0 < length <= MAX_BODY:
                return self._send(413, {"error": f"body must be 1-{MAX_BODY} bytes"})
            try:
                messages, n = validate(json.loads(self.rfile.read(length)))
                result = model.generate(messages, n)
            except (ValueError, json.JSONDecodeError) as exc:
                return self._send(400, {"error": str(exc)})
            except Exception as exc:  # GPU or model failure: report, keep serving
                return self._send(500, {"error": f"{type(exc).__name__}: {exc}"[:300]})
            self._send(200, {**result, **model.identity()})

        def log_message(self, fmt: str, *args) -> None:  # one line per request, no bodies
            print(f"{self.address_string()} {fmt % args}", flush=True)

    return Handler


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--adapter", type=Path, help="LoRA adapter directory (omit to serve the untrained base model)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("the inference server only binds to loopback")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    model = Model(args.adapter)
    print(f"serving {model.identity()} on http://{args.host}:{args.port}", flush=True)
    ThreadingHTTPServer((args.host, args.port), make_handler(model, os.environ.get("FAILTRACE_SLM_TOKEN"))) \
        .serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
