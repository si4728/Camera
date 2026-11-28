"""문 개폐 감지용 ArUco 마커 이미지 생성 CLI.

인쇄해서 문짝/문틀에 붙일 마커 PNG를 만든다. 특정 마커 ID가 실제 카메라
각도/압축 조건에서 잘 안 잡히면(예: door_state 실기 검증에서 확인된 마커1
검출 불안정 문제), 같은 딕셔너리 내 다른 ID로 다시 뽑아 교체 테스트하는
용도로 쓴다.

사용 예 (backend/ 디렉토리에서 실행):
    python app/vision_ai/pipelines/general_camera/calibration/generate_door_marker.py \
        --id 3 --size 1000 --output markers/id_3.png
    python app/vision_ai/pipelines/general_camera/calibration/generate_door_marker.py \
        --dictionary DICT_4X4_50 --id 0 4 5 6 --size 1000 --output-dir markers/
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 이 스크립트는 app 패키지를 import하지 않지만, 같은 폴더의 calibrate_door.py와
# 실행 방식을 통일하기 위해 backend/를 sys.path에 넣어둔다.
sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

import cv2


def generate_marker(dictionary_name: str, marker_id: int, size_px: int) -> cv2.typing.MatLike:
    """지정한 딕셔너리/ID/크기로 ArUco 마커 이미지 1장을 생성한다."""
    dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dictionary_name))
    return cv2.aruco.generateImageMarker(dictionary, marker_id, size_px)


def main() -> None:
    """CLI 인자로 받은 ID(들)에 대해 마커 이미지를 생성해 파일로 저장한다."""
    parser = argparse.ArgumentParser(description="문 개폐 감지용 ArUco 마커 이미지 생성")
    parser.add_argument(
        "--dictionary", default="DICT_4X4_50", help="ArUco 딕셔너리 이름 (기존 마커와 맞춰야 함)"
    )
    parser.add_argument("--id", type=int, nargs="+", required=True, help="생성할 마커 ID(들)")
    parser.add_argument("--size", type=int, default=1000, help="마커 한 변 픽셀 크기(인쇄 해상도)")

    output_group = parser.add_mutually_exclusive_group(required=True)
    output_group.add_argument("--output", help="ID를 1개만 줄 때: 저장할 파일 경로")
    output_group.add_argument(
        "--output-dir", help="ID를 여러 개 줄 때: 저장할 폴더(파일명은 자동 생성)"
    )

    args = parser.parse_args()

    if args.output and len(args.id) != 1:
        parser.error(
            "--output은 --id를 1개만 줄 때만 쓸 수 있습니다. 여러 개면 --output-dir을 쓰세요."
        )

    for marker_id in args.id:
        image = generate_marker(args.dictionary, marker_id, args.size)

        if args.output:
            path = Path(args.output)
        else:
            filename = f"{args.dictionary.lower()}_id_{marker_id}_{args.size}px.png"
            path = Path(args.output_dir) / filename

        path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(path), image)
        print(f"저장됨: {path}")


if __name__ == "__main__":
    main()
