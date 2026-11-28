"""Isolated, offline PyTorch export/parity worker (no server runtime imports)."""
from __future__ import annotations

import argparse
import os
from pathlib import Path

os.environ["YOLO_AUTOINSTALL"] = "false"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("export", "parity"))
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    # Confine library caches/settings to this run; never touch user configuration.
    config_dir = (args.output.parent if args.output else args.checkpoint.parent) / "ultralytics_config"
    config_dir.mkdir(parents=True, exist_ok=True)
    os.environ["YOLO_CONFIG_DIR"] = str(config_dir.resolve())
    import numpy as np
    import torch
    import ultralytics
    from ultralytics import YOLO
    import ultralytics.utils.torch_utils as torch_utils

    # Export's CPU banner otherwise probes hardware implicitly.
    torch_utils.get_cpu_info = lambda: "not inspected (permission restriction)"

    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    model = YOLO(str(args.checkpoint))
    if args.mode == "export":
        # The caller copies the checkpoint into a fresh output directory first.
        result = model.export(format="onnx", device="cpu", imgsz=640, batch=1,
                              dynamic=False, simplify=False, opset=17, nms=False)
        print(f"exported: {result}")
        return
    network = model.model.cpu().float().fuse().eval()
    results = {}
    with np.load(args.input) as tensors, torch.inference_mode():
        for key in tensors.files:
            output = network(torch.from_numpy(tensors[key]))
            results[key] = (output[0] if isinstance(output, tuple) else output).numpy()
    results["torch_version"] = np.array(torch.__version__)
    results["ultralytics_version"] = np.array(ultralytics.__version__)
    np.savez(args.output, **results)


if __name__ == "__main__":
    main()
