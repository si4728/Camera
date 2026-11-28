"""활성 카메라마다 감지 루프를, 별도로 타임아웃 스윕 루프를 시작/종료한다."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select

from app.api.deps import get_nvr_client_factory
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import Camera
from app.db.session import SessionLocal
from app.services.orchestration.general_camera_loop import run_general_camera_loop
from app.services.orchestration.thermal_camera_loop import run_thermal_camera_loop
from app.services.orchestration.timeout_sweep import close_and_send_timed_out_events
from app.vision_ai.pipelines.general_camera.collision import CollisionDetector
from app.vision_ai.pipelines.general_camera.detector import (
    GeneralCameraDetector,
    PoseDetector,
    PPEDetector,
)
from app.vision_ai.pipelines.general_camera.fall import FallDetector
from app.vision_ai.pipelines.general_camera.intrusion import IntrusionDetector
from app.vision_ai.pipelines.thermal_camera.color_analysis import ColorTemperatureEstimator
from app.vision_ai.pipelines.thermal_camera.colorbar_range import ColorbarRangeReader
from app.vision_ai.pipelines.thermal_camera.temperature_event import TemperatureEventChecker

logger = get_logger(__name__)

#: 타임아웃된 이벤트를 END 처리하는 주기(close_timed_out_events 자체의 판정 주기와는
#: 별개로, 이 스윕이 얼마나 자주 도는지를 정한다).
_TIMEOUT_SWEEP_INTERVAL_SEC = 5.0

#: stop_all() 호출 후 루프들이 스스로 끝나기를 기다리는 최대 시간. 이 시간이 지나도
#: 안 끝나면(예: NVR 스트림이 멈춰서 read timeout까지 블로킹) 강제로 취소한다.
_STOP_GRACE_PERIOD_SEC = 10.0


def _split_class_names(raw: str) -> list[str]:
    return [name.strip() for name in raw.split(",") if name.strip()]


@dataclass
class _RunningLoop:
    task: asyncio.Task
    stop_event: asyncio.Event


def _load_active_camera_ids_by_type() -> tuple[list[int], list[int]]:
    """활성 카메라 id를 (GENERAL, THERMAL) 두 리스트로 나눠 반환한다."""
    db = SessionLocal()
    try:
        rows = db.execute(
            select(Camera.camera_id, Camera.camera_type).where(Camera.is_active.is_(True))
        ).all()
    finally:
        db.close()

    general_ids = [camera_id for camera_id, camera_type in rows if camera_type == "GENERAL"]
    thermal_ids = [camera_id for camera_id, camera_type in rows if camera_type == "THERMAL"]
    return general_ids, thermal_ids


def _run_timeout_sweep() -> None:
    db = SessionLocal()
    try:
        close_and_send_timed_out_events(db)
    finally:
        db.close()


async def _sleep_or_stop(stop_event: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=seconds)
    except (TimeoutError, asyncio.TimeoutError):  # noqa: UP041 - 3.10/3.11+ 둘 다 안전하게
        pass


async def _run_timeout_sweep_loop(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            await asyncio.to_thread(_run_timeout_sweep)
        except Exception:  # noqa: BLE001 - 한 번의 스윕 실패가 다음 스윕까지 막으면 안 됨
            logger.exception("타임아웃 이벤트 스윕 실행 중 오류")
        await _sleep_or_stop(stop_event, _TIMEOUT_SWEEP_INTERVAL_SEC)


class CameraOrchestrationManager:
    """활성 카메라마다 감지 루프를, 별도로 타임아웃 스윕 루프를 관리한다."""

    def __init__(self) -> None:
        self._camera_loops: dict[int, _RunningLoop] = {}
        self._sweep_loop: _RunningLoop | None = None

    def _start_loop(
        self,
        registry: dict[int, _RunningLoop] | None,
        key: int | str,
        coro_factory: Callable[[asyncio.Event], Coroutine[Any, Any, None]],
    ) -> _RunningLoop:
        stop_event = asyncio.Event()
        task = asyncio.create_task(coro_factory(stop_event), name=f"orchestration-loop-{key}")
        running = _RunningLoop(task=task, stop_event=stop_event)
        if registry is not None:
            registry[key] = running  # type: ignore[index]
        return running

    async def start_all(self) -> None:
        """활성 카메라마다 감지 루프를 시작하고, 타임아웃 스윕 루프도 함께 시작한다."""
        if self._camera_loops or self._sweep_loop is not None:
            raise RuntimeError("이미 시작된 CameraOrchestrationManager입니다.")

        settings = get_settings()
        nvr_client_factory = get_nvr_client_factory()
        general_ids, thermal_ids = await asyncio.to_thread(_load_active_camera_ids_by_type)

        if settings.general_camera_model_path:
            class_names = _split_class_names(settings.general_camera_class_names)
            detector = GeneralCameraDetector(
                settings.general_camera_model_path,
                class_names,
                conf_thres=settings.general_camera_conf_threshold,
            )
            intrusion_detector = IntrusionDetector()
            collision_detector = CollisionDetector(approach_ratio=settings.collision_approach_ratio)

            # PPE는 가상펜스/충돌위험과 별개의 onnx 모델이라 경로가 없으면 그냥
            # None으로 두고, run_general_camera_loop()가 PPE 처리를 건너뛴다.
            ppe_detector: PPEDetector | None = None
            if settings.ppe_model_path:
                ppe_detector = PPEDetector(
                    settings.ppe_model_path,
                    _split_class_names(settings.ppe_class_names),
                    unsafe_classes=_split_class_names(settings.ppe_unsafe_classes),
                    conf_thres=settings.ppe_conf_threshold,
                )
            else:
                logger.warning("ppe_model_path가 비어 있어 PPE 판정을 시작하지 않습니다.")

            # 전도(FALL_DOWN)는 포즈 키포인트가 필요해 PPE와 마찬가지로 별도 onnx
            # 세션(PoseDetector)이 필요하다 - fall_model_path가 비어 있으면 전도
            # 판정만 빠진 채로 나머지(가상펜스/충돌위험/PPE)는 그대로 돈다.
            pose_detector: PoseDetector | None = None
            fall_detector: FallDetector | None = None
            if settings.fall_model_path:
                pose_detector = PoseDetector(
                    settings.fall_model_path, conf_thres=settings.pose_conf_threshold
                )
                fall_detector = FallDetector(
                    inference_interval_sec=settings.fall_inference_interval_sec,
                    kp_conf_min=settings.fall_conf_threshold,
                )
            else:
                logger.warning(
                    "fall_model_path가 비어 있어 전도(FALL_DOWN) 판정을 시작하지 않습니다."
                )

            for camera_id in general_ids:
                self._start_loop(
                    self._camera_loops,
                    camera_id,
                    lambda stop_event, camera_id=camera_id: run_general_camera_loop(
                        camera_id,
                        nvr_client_factory=nvr_client_factory,
                        detector=detector,
                        intrusion_detector=intrusion_detector,
                        collision_detector=collision_detector,
                        ppe_detector=ppe_detector,
                        pose_detector=pose_detector,
                        fall_detector=fall_detector,
                        stop_event=stop_event,
                    ),
                )
            logger.info(
                "일반 카메라 감지 루프 %d개 시작: camera_ids=%s", len(general_ids), general_ids
            )
        else:
            logger.warning(
                "general_camera_model_path가 비어 있어 일반 카메라 감지 루프를 시작하지 않습니다"
                "(camera_ids=%s)",
                general_ids,
            )

        estimator = ColorTemperatureEstimator()
        colorbar_reader = ColorbarRangeReader(min_score=settings.thermal_ocr_min_score)
        checker = TemperatureEventChecker()

        for camera_id in thermal_ids:
            self._start_loop(
                self._camera_loops,
                camera_id,
                lambda stop_event, camera_id=camera_id: run_thermal_camera_loop(
                    camera_id,
                    nvr_client_factory=nvr_client_factory,
                    estimator=estimator,
                    colorbar_reader=colorbar_reader,
                    checker=checker,
                    stop_event=stop_event,
                ),
            )
        logger.info(
            "열화상 카메라 감지 루프 %d개 시작: camera_ids=%s", len(thermal_ids), thermal_ids
        )

        self._sweep_loop = self._start_loop(None, "timeout-sweep", _run_timeout_sweep_loop)

    async def stop_all(self) -> None:
        """실행 중인 모든 루프에 종료를 신호하고, 끝날 때까지 기다린다(유예 시간 이후 강제 취소)."""
        all_loops = list(self._camera_loops.values())
        if self._sweep_loop is not None:
            all_loops.append(self._sweep_loop)

        for loop in all_loops:
            loop.stop_event.set()

        tasks = [loop.task for loop in all_loops]
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=_STOP_GRACE_PERIOD_SEC)
            for task in pending:
                logger.warning(
                    "루프가 유예 시간 내 종료되지 않아 강제 취소합니다: %s", task.get_name()
                )
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

        self._camera_loops.clear()
        self._sweep_loop = None
