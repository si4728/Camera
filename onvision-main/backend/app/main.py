"""OnVision backend (FastAPI) 진입점.

NVR 연동, 비전 AI 엔진, 구역·RoI 설정, 임계값 관리, 이벤트 처리는
별도 서버가 아니라 이 FastAPI 프로세스 내부 모듈로 구현된다.

앱 기동 시 lifespan이 활성 카메라마다 백그라운드 감지 루프를(그리고 타임아웃
이벤트 스윕 루프를) 시작하고, 종료 시 전부 정리한다(`services.orchestration.manager`
참고).
"""

import torch  # noqa: F401 # isort: skip
import onnxruntime  # isort: skip

onnxruntime.preload_dlls()

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.cameras import router as cameras_router
from app.api.events import router as events_router
from app.api.nvr import router as nvr_router
from app.api.thresholds import router as thresholds_router
from app.api.zones import router as zones_router
from app.core.exceptions import register_exception_handlers
from app.core.logging import get_logger, setup_logging
from app.services.orchestration.manager import CameraOrchestrationManager

setup_logging()

logger = get_logger(__name__)

orchestration_manager = CameraOrchestrationManager()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    logger.info("OnVision 백엔드 기동 시작: 카메라 감지 루프 초기화 중")
    await orchestration_manager.start_all()
    logger.info("OnVision 백엔드 기동 완료")
    try:
        yield
    finally:
        logger.info("OnVision 백엔드 종료 시작: 카메라 감지 루프 정리 중")
        await orchestration_manager.stop_all()
        logger.info("OnVision 백엔드 종료 완료")


app = FastAPI(
    title="OnVision Backend",
    description="2026년 안전한 조선소 작업환경 구축사업 - 비전 AI 안전 모니터링 백엔드",
    version="0.1.0",
    lifespan=lifespan,
)
register_exception_handlers(app)
app.include_router(nvr_router)
app.include_router(cameras_router)
app.include_router(zones_router)
app.include_router(thresholds_router)
app.include_router(events_router)


@app.get("/health")
def health_check() -> dict[str, str]:
    """서비스 생존 여부를 확인하는 헬스체크 엔드포인트."""
    return {"status": "ok"}
