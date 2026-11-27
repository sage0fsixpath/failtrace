"""Check the training environment: CUDA visible, and a 4-bit (QLoRA-style) layer runs on the GPU.

    training\\.venv\\Scripts\\python training\\check_gpu.py

Downloads nothing. It does not load the real model; that measurement (peak memory for
Qwen2.5-Coder-1.5B at the planned sequence length) is a separate step.
"""

from __future__ import annotations

import platform
import sys


def main() -> int:
    import torch

    print(f"python {platform.python_version()}  torch {torch.__version__}  cuda runtime {torch.version.cuda}")
    if not torch.cuda.is_available():
        print("FAIL: CUDA is not available to PyTorch")
        return 1
    props = torch.cuda.get_device_properties(0)
    print(f"gpu {props.name}  {props.total_memory / 2**30:.1f} GiB  compute capability {props.major}.{props.minor}")
    print(f"bf16 supported: {torch.cuda.is_bf16_supported()}")

    a = torch.randn(2048, 2048, device="cuda", dtype=torch.float16)
    torch.cuda.synchronize()
    _ = (a @ a).sum().item()
    print("fp16 matmul on GPU: ok")

    import bitsandbytes as bnb
    import peft
    import transformers

    print(f"transformers {transformers.__version__}  peft {peft.__version__}  bitsandbytes {bnb.__version__}")
    layer = bnb.nn.Linear4bit(1024, 1024, bias=False, compute_dtype=torch.bfloat16, quant_type="nf4").cuda()
    x = torch.randn(4, 1024, device="cuda", dtype=torch.bfloat16)
    y = layer(x)
    torch.cuda.synchronize()
    assert y.shape == (4, 1024) and torch.isfinite(y).all()
    print(f"4-bit NF4 layer forward on GPU: ok  (peak allocated {torch.cuda.max_memory_allocated() / 2**20:.0f} MiB)")
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
