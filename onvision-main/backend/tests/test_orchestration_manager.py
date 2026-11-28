"""`app/services/orchestration/manager.py`(카메라별 루프 + 타임아웃 스윕 시작/종료) 동작 확인.

실제 NVR/onnx 없이, `run_general_camera_loop`/`run_thermal_camera_loop`를 "stop_event가
set될 때까지 대기만 하는" 가짜로 바꿔치기해서 매니저가 책임지는 부분만 검증한다:
활성 카메라마다 루프를 시작하는지, GENERAL 모델 경로가 비어 있으면 GENERAL 루프를
아예 시작하지 않는지, 타임아웃 스윕 루프가 주기적으로 도는지, `stop_all()`이 전부
깔끔하게 멈추는지.
"""

import asyncio
from collections.abc import Generator

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    Camera,
    Event,
    EventObject,
    EventObjectPosition,
    EventSendLog,
    EventType,
    NvrInfo,
    ThresholdSetting,
    Zone,
)
from app.services.orchestration import manager
from tests.conftest import autoincrement_pk, create_sqlite_engine

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def _fake_camera_loop(camera_id, *, stop_event, **kwargs) -> None:
    """실제 루프처럼 stop_event가 set될 때까지 계속 도는 것을 흉내."""
    await stop_event.wait()


@pytest.fixture(autouse=True)
def _no_paddleocr(monkeypatch: pytest.MonkeyPatch) -> None:
    """`ColorbarRangeReader()`는 기본값으로 PaddleOCR 모델을 로드하는데, 샌드박스에는
    `paddleocr` 패키지가 없다(운영 배포 의존성) — 매니저가 항상 만드는 객체라 모든
    테스트에 적용한다."""
    monkeypatch.setattr(manager, "ColorbarRangeReader", lambda **kwargs: object())


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Generator[Session, None, None]:
    engine = create_sqlite_engine(
        NvrInfo.__table__,
        Camera.__table__,
        Zone.__table__,
        EventType.__table__,
        ThresholdSetting.__table__,
        Event.__table__,
        EventObject.__table__,
        EventObjectPosition.__table__,
        EventSendLog.__table__,
    )
    listeners = [
        (NvrInfo, autoincrement_pk(NvrInfo, "nvr_id")),
        (Camera, autoincrement_pk(Camera, "camera_id")),
    ]
    session_factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        for model, listener in listeners:
            sa_event.remove(model, "before_insert", listener)
        engine.dispose()


@pytest.fixture
def patched_session_local(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> Generator[sessionmaker, None, None]:
    session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
    monkeypatch.setattr(manager, "SessionLocal", session_factory)
    return session_factory


def _seed_camera(db: Session, *, camera_type: str, is_active: bool = True) -> Camera:
    nvr = NvrInfo(
        nvr_name="엠스톤 NVR",
        ip_address="192.168.0.10",
        port=8080,
        account_id="onbranding",
        account_password="encrypted",
        api_base_url="http://192.168.0.10:8080",
    )
    db.add(nvr)
    db.flush()
    camera = Camera(
        nvr_id=nvr.nvr_id,
        channel_no=db.query(Camera).count() + 1,
        camera_name=f"카메라-{camera_type}",
        camera_type=camera_type,
        screen_width=1920,
        screen_height=1080,
        is_active=is_active,
    )
    db.add(camera)
    db.commit()
    db.refresh(camera)
    return camera


def _settings(**overrides):
    from types import SimpleNamespace

    base = {
        "general_camera_model_path": "",
        "general_camera_class_names": "",
        "ppe_model_path": "",
        "ppe_class_names": "",
        "ppe_unsafe_classes": "",
        "fall_model_path": "",
        "fall_inference_interval_sec": 0.5,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


async def test_starts_only_thermal_loop_when_general_model_path_unset(
    db: Session, patched_session_local: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    general_camera = _seed_camera(db, camera_type="GENERAL")
    thermal_camera = _seed_camera(db, camera_type="THERMAL")
    _seed_camera(db, camera_type="GENERAL", is_active=False)  # 비활성 - 시작 안 됨

    monkeypatch.setattr(manager, "get_settings", lambda: _settings())
    monkeypatch.setattr(manager, "run_general_camera_loop", _fake_camera_loop)
    monkeypatch.setattr(manager, "run_thermal_camera_loop", _fake_camera_loop)
    monkeypatch.setattr(manager, "_run_timeout_sweep", lambda: None)

    mgr = manager.CameraOrchestrationManager()
    await mgr.start_all()

    try:
        assert general_camera.camera_id not in mgr._camera_loops
        assert thermal_camera.camera_id in mgr._camera_loops
        assert mgr._sweep_loop is not None
        assert not mgr._sweep_loop.task.done()
    finally:
        await mgr.stop_all()

    assert mgr._camera_loops == {}
    assert mgr._sweep_loop is None


async def test_starts_general_loop_when_model_path_set(
    db: Session, patched_session_local: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    general_camera = _seed_camera(db, camera_type="GENERAL")

    monkeypatch.setattr(
        manager, "get_settings", lambda: _settings(general_camera_model_path="/fake/model.onnx")
    )
    monkeypatch.setattr(manager, "GeneralCameraDetector", lambda model_path, class_names: object())
    monkeypatch.setattr(manager, "run_general_camera_loop", _fake_camera_loop)
    monkeypatch.setattr(manager, "run_thermal_camera_loop", _fake_camera_loop)
    monkeypatch.setattr(manager, "_run_timeout_sweep", lambda: None)

    mgr = manager.CameraOrchestrationManager()
    await mgr.start_all()

    try:
        assert general_camera.camera_id in mgr._camera_loops
    finally:
        await mgr.stop_all()


async def test_starts_fall_detector_when_fall_model_path_set(
    db: Session, patched_session_local: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """fall_model_path가 있으면 PoseDetector/FallDetector를 만들어 루프에 넘겨준다."""
    general_camera = _seed_camera(db, camera_type="GENERAL")

    captured_kwargs: dict = {}

    async def _capturing_camera_loop(camera_id, *, stop_event, **kwargs) -> None:
        captured_kwargs.update(kwargs)
        await stop_event.wait()

    monkeypatch.setattr(
        manager,
        "get_settings",
        lambda: _settings(
            general_camera_model_path="/fake/model.onnx", fall_model_path="/fake/pose.onnx"
        ),
    )
    monkeypatch.setattr(manager, "GeneralCameraDetector", lambda model_path, class_names: object())
    monkeypatch.setattr(manager, "PoseDetector", lambda model_path: object())
    monkeypatch.setattr(manager, "FallDetector", lambda inference_interval_sec: object())
    monkeypatch.setattr(manager, "run_general_camera_loop", _capturing_camera_loop)
    monkeypatch.setattr(manager, "run_thermal_camera_loop", _fake_camera_loop)
    monkeypatch.setattr(manager, "_run_timeout_sweep", lambda: None)

    mgr = manager.CameraOrchestrationManager()
    await mgr.start_all()
    await asyncio.sleep(0)  # 스케줄된 카메라 루프 태스크가 첫 줄까지는 실행되도록 양보

    try:
        assert general_camera.camera_id in mgr._camera_loops
        assert captured_kwargs["pose_detector"] is not None
        assert captured_kwargs["fall_detector"] is not None
    finally:
        await mgr.stop_all()


async def test_fall_detector_none_when_fall_model_path_unset(
    db: Session, patched_session_local: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """fall_model_path가 비어 있으면 pose/fall detector 없이(None) 나머지 판정은 그대로 돈다."""
    general_camera = _seed_camera(db, camera_type="GENERAL")

    captured_kwargs: dict = {}

    async def _capturing_camera_loop(camera_id, *, stop_event, **kwargs) -> None:
        captured_kwargs.update(kwargs)
        await stop_event.wait()

    monkeypatch.setattr(
        manager, "get_settings", lambda: _settings(general_camera_model_path="/fake/model.onnx")
    )
    monkeypatch.setattr(manager, "GeneralCameraDetector", lambda model_path, class_names: object())
    monkeypatch.setattr(manager, "run_general_camera_loop", _capturing_camera_loop)
    monkeypatch.setattr(manager, "run_thermal_camera_loop", _fake_camera_loop)
    monkeypatch.setattr(manager, "_run_timeout_sweep", lambda: None)

    mgr = manager.CameraOrchestrationManager()
    await mgr.start_all()
    await asyncio.sleep(0)  # 스케줄된 카메라 루프 태스크가 첫 줄까지는 실행되도록 양보

    try:
        assert general_camera.camera_id in mgr._camera_loops
        assert captured_kwargs["pose_detector"] is None
        assert captured_kwargs["fall_detector"] is None
    finally:
        await mgr.stop_all()


async def test_starting_twice_raises(
    db: Session, patched_session_local: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager, "get_settings", lambda: _settings())
    monkeypatch.setattr(manager, "run_general_camera_loop", _fake_camera_loop)
    monkeypatch.setattr(manager, "run_thermal_camera_loop", _fake_camera_loop)
    monkeypatch.setattr(manager, "_run_timeout_sweep", lambda: None)

    mgr = manager.CameraOrchestrationManager()
    await mgr.start_all()
    try:
        with pytest.raises(RuntimeError):
            await mgr.start_all()
    finally:
        await mgr.stop_all()


async def test_timeout_sweep_runs_periodically(
    db: Session, patched_session_local: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager, "get_settings", lambda: _settings())
    monkeypatch.setattr(manager, "run_general_camera_loop", _fake_camera_loop)
    monkeypatch.setattr(manager, "run_thermal_camera_loop", _fake_camera_loop)
    monkeypatch.setattr(manager, "_TIMEOUT_SWEEP_INTERVAL_SEC", 0.001)

    sweep_calls = 0

    def _fake_sweep() -> None:
        nonlocal sweep_calls
        sweep_calls += 1

    monkeypatch.setattr(manager, "_run_timeout_sweep", _fake_sweep)

    mgr = manager.CameraOrchestrationManager()
    await mgr.start_all()
    try:
        await asyncio.sleep(0.3)
        assert sweep_calls >= 2
    finally:
        await mgr.stop_all()
