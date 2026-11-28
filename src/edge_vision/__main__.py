from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict
from datetime import datetime

from .domain import CameraConfig
from .stream import BackoffPolicy, FrameBroker, StreamWorker, SyntheticFrameSource


def json_default(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Edge Vision platform foundation")
    parser.add_argument("--demo", action="store_true", help="run a synthetic stream")
    parser.add_argument("--seconds", type=float, default=5.0)
    args = parser.parse_args()
    if not args.demo:
        parser.print_help()
        return

    camera = CameraConfig("demo-01", "Synthetic Camera", "rtsp://localhost/demo")
    broker = FrameBroker(capacity=2)
    worker = StreamWorker(
        camera,
        lambda cfg: SyntheticFrameSource(cfg.id, fps=20),
        broker,
        BackoffPolicy(initial_seconds=0.01, maximum_seconds=0.1, jitter_ratio=0),
    )
    worker.start()
    time.sleep(args.seconds)
    worker.stop()
    print(json.dumps(asdict(worker.health()), default=json_default, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

