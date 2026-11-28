"""현장 카메라별 문 개폐 캘리브레이션 CLI.

카메라마다 설치 위치/각도가 달라 "닫힘" 기준(마커 위치·면적)도 카메라마다
새로 재야 한다. 이 스크립트는 지정한 NVR 채널에서 (문이 닫힌 상태의) 스냅샷을
1장 받아 calibrate_door()를 돌리고, 결과를 JSON 파일로 저장한다.

사용 예 (backend/ 디렉토리에서 실행):
    python app/vision_ai/pipelines/general_camera/calibration/calibrate_door.py \
        --ip 172.30.1.250 --port 84 \
        --account-id admin --account-password 'password' \
        --channel 5 --marker-ids 1 2 \
        --output app/vision_ai/pipelines/general_camera/calibration/data/door_ch5.json \
        --preview

주의: 실행 시점에 카메라가 비추는 문이 반드시 "닫힌" 상태여야 한다 — 이
스크립트는 그 순간의 마커 위치/면적을 기준값으로 그대로 저장한다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

# backend/ 디렉토리를 sys.path에 넣어 `app` 패키지를 찾을 수 있게 한다.
# 이 파일이 app/ 패키지 안(general_camera/calibration/)에 있어서 직접
# 실행하면(python .../calibrate_door.py) `app`이 자동으로는 안 잡힌다.
sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

import cv2
import numpy as np

from app.nvr_integration.client import EmstoneNvrClient
from app.nvr_integration.schemas import NvrAuthType, NvrConnectionInfo
from app.vision_ai.pipelines.general_camera.door_state import (
    calibrate_door,
    calibration_to_dict,
    detect_door_state,
    render_debug_overlay,
)


async def _fetch_snapshot(connection: NvrConnectionInfo, channel_no: int) -> np.ndarray:
    """NVR에서 스냅샷 1장을 받아 디코딩된 프레임으로 반환한다."""
    async with EmstoneNvrClient(connection, auth_type=NvrAuthType.DIGEST) as client:
        jpeg_bytes = await client.get_snapshot(channel_no=channel_no)
    return cv2.imdecode(np.frombuffer(jpeg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)


async def run(args: argparse.Namespace) -> None:
    """스냅샷으로 캘리브레이션을 실행하고 결과를 JSON(선택적으로 미리보기 이미지)으로 저장한다."""
    connection = NvrConnectionInfo(
        ip_address=args.ip,
        port=args.port,
        account_id=args.account_id,
        account_password=args.account_password,
        api_base_url=f"http://{args.ip}:{args.port}",
    )

    frame = await _fetch_snapshot(connection, args.channel)

    calibration = calibrate_door(
        frame,
        tuple(args.marker_ids),
        max_position_shift_px=args.max_position_shift_px,
        max_area_ratio_diff=args.max_area_ratio_diff,
    )

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(calibration_to_dict(calibration), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"캘리브레이션 저장 완료: {output_path}")
    for leaf in calibration.leaves:
        print(f"  marker_id={leaf.marker_id} center=({leaf.closed_center_x:.1f}, "
              f"{leaf.closed_center_y:.1f}) area={leaf.closed_area:.1f}")

    if args.preview:
        result = detect_door_state(frame, camera_id=args.channel, calibration=calibration)
        overlay = render_debug_overlay(frame, calibration, result)
        preview_path = output_path.with_suffix(".preview.jpg")
        cv2.imwrite(str(preview_path), overlay)
        print(f"미리보기 이미지 저장: {preview_path} (캘리브레이션 직후라 CLOSED로 나와야 정상)")


def main() -> None:
    """CLI 인자를 파싱하고 run()을 실행한다."""
    parser = argparse.ArgumentParser(description="현장 카메라별 문 개폐 캘리브레이션")
    parser.add_argument("--ip", required=True, help="NVR IP 주소")
    parser.add_argument("--port", type=int, required=True, help="NVR HTTP API 포트")
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--account-password", required=True)
    parser.add_argument("--channel", type=int, required=True, help="NVR 채널 번호")
    parser.add_argument(
        "--marker-ids", type=int, nargs="+", required=True, help="문짝별 ArUco 마커 ID들"
    )
    parser.add_argument(
        "--max-position-shift-px",
        type=float,
        default=30.0,
        help="닫힘 기준 대비 허용 위치 이동(px)",
    )
    parser.add_argument(
        "--max-area-ratio-diff",
        type=float,
        default=0.5,
        help="닫힘 기준 대비 허용 면적 변화율(0~1)",
    )
    parser.add_argument("--output", required=True, help="캘리브레이션 결과 JSON 저장 경로")
    parser.add_argument(
        "--preview", action="store_true", help="캘리브레이션 직후 판정 결과를 이미지로 저장"
    )
    args = parser.parse_args()

    asyncio.run(run(args))


if __name__ == "__main__":
    main()
