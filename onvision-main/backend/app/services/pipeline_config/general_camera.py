"""일반 카메라(가상펜스/충돌위험/PPE 미착용/전도/문 개폐) 판정에 필요한 DB 설정을
vision_ai 파이프라인이 요구하는 모양으로 조립한다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import Camera
from app.services.event.general_camera_formatter import PPE_CLS_NAME_TO_EVENT_TYPE_CODE
from app.services.event.lifecycle import is_event_type_enabled
from app.services.zone.margin import get_zone_event_type
from app.services.zone.polygon import list_zones
from app.vision_ai.pipelines.general_camera.door_state import DoorCalibration, calibration_from_dict

VIRTUAL_FENCE_EVENT_TYPE_CODE = "VIRTUAL_FENCE"
COLLISION_RISK_EVENT_TYPE_CODE = "COLLISION_RISK"
DOOR_OPEN_EVENT_TYPE_CODE = "DOOR_OPEN"
FALL_DOWN_EVENT_TYPE_CODE = "FALL_DOWN"

VIRTUAL_FENCE_TARGET_CLASSES: tuple[str, ...] = ("person",)

COLLISION_RISK_CLASS_PAIRS: tuple[tuple[str, str], ...] = (("person", "forklift"),)

logger = get_logger(__name__)


@dataclass
class GeneralCameraRuntimeConfig:
    """`GeneralCameraDetector.process_frame()`에 그대로 넘길 수 있는 카메라 1대분 설정.

    fall_enabled은 process_frame()의 인자는 아니다(전도는 포즈 키포인트가 필요해
    PPE와 마찬가지로 별도 onnx 세션(PoseDetector)+판정기(FallDetector)로 독립
    처리됨) - general_camera_loop.py가 포즈 추론까지 돌릴지 결정하는 데만 쓴다.
    """

    zones: list[dict]
    collision_pairs: list[tuple[str, str]]
    # PPEDetector.detect_all()이 낸 위반 중 실제로 이벤트화할 클래스 집합.
    # PPE는 구역이 필요 없는 이벤트 유형(requires_zone()이 False)이라 zones처럼
    # 구역별로 나뉘지 않고, 카메라 전체 기준 전역 스위치(event_type.is_active)만
    # 확인하면 된다.
    ppe_enabled_cls_names: set[str]
    # FALL_DOWN도 PPE와 마찬가지로 구역이 필요 없는 유형이라 전역 스위치만 확인한다.
    fall_enabled: bool = False
    door_calibration: DoorCalibration | None = None


def _load_door_calibration(camera: Camera) -> DoorCalibration | None:
    """카메라별 문 개폐 캘리브레이션을 로컬 JSON 파일에서 로드한다.

    현장 설치 데이터라 DB가 아니라 `door_calibration_dir/door_ch{channel_no}.json`
    파일로 관리한다(.env와 동일 성격, calibration/calibrate_door.py 산출물). 디렉토리
    설정이 비어 있거나 이 채널의 파일이 아직 없으면 None을 돌려주고, 이 경우 문 개폐
    감지는 켜져 있어도 동작하지 않는다(캘리브레이션 미완료 상태로 취급).
    """
    calibration_dir = get_settings().door_calibration_dir
    if not calibration_dir:
        return None

    path = Path(calibration_dir) / f"door_ch{camera.channel_no}.json"
    if not path.exists():
        logger.warning(
            "DOOR_OPEN이 켜져 있지만 캘리브레이션 파일이 없어 문 개폐 감지를 건너뜁니다: "
            "camera_id=%s, path=%s",
            camera.camera_id,
            path,
        )
        return None

    return calibration_from_dict(json.loads(path.read_text(encoding="utf-8")))


def build_general_camera_config(db: Session, camera: Camera) -> GeneralCameraRuntimeConfig:
    """카메라 1대의 활성 구역·감지기능 매핑을 `process_frame()`이 쓸
    zones/collision_pairs/ppe_enabled_cls_names/fall_enabled/door_calibration으로
    조립한다.
    """
    if camera.camera_type != "GENERAL":
        raise ValueError(f"GENERAL 카메라가 아닙니다(camera_id={camera.camera_id}).")

    zones_config: list[dict] = []
    for zone in list_zones(db, camera_id=camera.camera_id, is_active=True):
        if not is_event_type_enabled(db, VIRTUAL_FENCE_EVENT_TYPE_CODE, zone_id=zone.zone_id):
            continue

        mapping = get_zone_event_type(db, zone.zone_id, VIRTUAL_FENCE_EVENT_TYPE_CODE)
        zones_config.append(
            {
                "zone_id": zone.zone_id,
                "polygon_points": zone.polygon_points,
                "target_classes": list(VIRTUAL_FENCE_TARGET_CLASSES),
                "warning_margin_px": mapping.warning_margin_px,
                "screen_width": zone.screen_width,
                "screen_height": zone.screen_height,
            }
        )

    collision_pairs: list[tuple[str, str]] = []
    if is_event_type_enabled(db, COLLISION_RISK_EVENT_TYPE_CODE, zone_id=None):
        collision_pairs = list(COLLISION_RISK_CLASS_PAIRS)

    ppe_enabled_cls_names = {
        cls_name
        for cls_name, event_type_code in PPE_CLS_NAME_TO_EVENT_TYPE_CODE.items()
        if is_event_type_enabled(db, event_type_code, zone_id=None)
    }

    fall_enabled = is_event_type_enabled(db, FALL_DOWN_EVENT_TYPE_CODE, zone_id=None)

    door_calibration: DoorCalibration | None = None
    if is_event_type_enabled(db, DOOR_OPEN_EVENT_TYPE_CODE, zone_id=None):
        door_calibration = _load_door_calibration(camera)

    return GeneralCameraRuntimeConfig(
        zones=zones_config,
        collision_pairs=collision_pairs,
        ppe_enabled_cls_names=ppe_enabled_cls_names,
        fall_enabled=fall_enabled,
        door_calibration=door_calibration,
    )
