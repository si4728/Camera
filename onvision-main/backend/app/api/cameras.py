"""카메라 등록, NVR 채널 매핑 API (`camera`, camera_type GENERAL/THERMAL)"""

from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import NvrClientFactory, get_nvr_client_factory
from app.core.exceptions import ConflictError, NotFoundError
from app.db.models import Camera, NvrInfo
from app.db.session import get_db
from app.schemas.cameras import CameraCreate, CameraRead, CameraUpdate

router = APIRouter(prefix="/api/cameras", tags=["cameras"])


def _get_camera_or_404(db: Session, camera_id: int) -> Camera:
    camera = db.get(Camera, camera_id)
    if camera is None:
        raise NotFoundError(f"camera_id={camera_id} not found")
    return camera


def _ensure_nvr_exists(db: Session, nvr_id: int) -> None:
    if db.get(NvrInfo, nvr_id) is None:
        raise NotFoundError(f"nvr_id={nvr_id} not found")


def _get_camera_and_nvr_or_404(db: Session, camera_id: int) -> tuple[Camera, NvrInfo]:
    """Live 스트림 프록시용으로 카메라와 소속 NVR을 함께 조회한다"""
    camera = _get_camera_or_404(db, camera_id)
    nvr = db.get(NvrInfo, camera.nvr_id)
    if nvr is None:
        raise NotFoundError(f"camera_id={camera_id}의 nvr_id={camera.nvr_id}를 찾을 수 없습니다.")
    return camera, nvr


@router.post("", response_model=CameraRead, status_code=status.HTTP_201_CREATED)
def create_camera(payload: CameraCreate, db: Session = Depends(get_db)) -> Camera:
    """카메라를 신규 등록하고 NVR 채널에 매핑한다."""
    _ensure_nvr_exists(db, payload.nvr_id)

    camera = Camera(
        nvr_id=payload.nvr_id,
        channel_no=payload.channel_no,
        camera_name=payload.camera_name,
        camera_type=payload.camera_type.value,
        eq_id=payload.eq_id,
        install_location=payload.install_location,
        screen_width=payload.screen_width,
        screen_height=payload.screen_height,
        is_active=payload.is_active,
    )
    db.add(camera)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            f"nvr_id={payload.nvr_id}의 channel_no={payload.channel_no}에 이미 카메라가 "
            f"등록되어 있거나, eq_id={payload.eq_id!r}가 다른 카메라와 중복됩니다."
        ) from exc
    db.refresh(camera)
    return camera


@router.get("", response_model=list[CameraRead])
def list_cameras(nvr_id: int | None = None, db: Session = Depends(get_db)) -> list[Camera]:
    """카메라 목록을 조회한다. `nvr_id`를 주면 해당 NVR에 매핑된 카메라만 반환한다."""
    stmt = select(Camera).order_by(Camera.camera_id)
    if nvr_id is not None:
        stmt = stmt.where(Camera.nvr_id == nvr_id)
    return list(db.execute(stmt).scalars().all())


@router.get("/{camera_id}", response_model=CameraRead)
def get_camera(camera_id: int, db: Session = Depends(get_db)) -> Camera:
    """카메라 1건을 조회한다."""
    return _get_camera_or_404(db, camera_id)


@router.patch("/{camera_id}", response_model=CameraRead)
def update_camera(camera_id: int, payload: CameraUpdate, db: Session = Depends(get_db)) -> Camera:
    """카메라 정보를 부분 수정한다. 전달하지 않은 필드는 기존 값을 유지한다."""
    camera = _get_camera_or_404(db, camera_id)

    updates = payload.model_dump(exclude_unset=True, exclude={"camera_type"})
    if "nvr_id" in updates:
        _ensure_nvr_exists(db, updates["nvr_id"])

    for field, value in updates.items():
        setattr(camera, field, value)
    if payload.camera_type is not None:
        camera.camera_type = payload.camera_type.value

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            f"camera_id={camera_id} 수정 결과가 다른 카메라와 nvr_id/channel_no 또는 "
            "eq_id가 중복됩니다."
        ) from exc
    db.refresh(camera)
    return camera


@router.delete("/{camera_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_camera(camera_id: int, db: Session = Depends(get_db)) -> None:
    """카메라를 삭제한다.

    이 카메라를 참조하는 구역(zone)·이벤트(event)·임계값(threshold_setting)이 남아있으면
    FK 제약으로 삭제가 거부되며, 이를 `ConflictError`(409)로 변환해 알린다.
    """
    _get_camera_or_404(db, camera_id)
    try:
        db.execute(delete(Camera).where(Camera.camera_id == camera_id))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            f"camera_id={camera_id}를 참조하는 구역/이벤트/임계값이 있어 삭제할 수 "
            "없습니다. 먼저 관련 데이터를 정리하세요."
        ) from exc


# --- Live 스트림 참고 영상 프록시 -------------------


@router.get("/{camera_id}/live/mjpeg")
async def stream_camera_mjpeg(
    camera_id: int,
    db: Session = Depends(get_db),
    build_nvr_client: NvrClientFactory = Depends(get_nvr_client_factory),
) -> StreamingResponse:
    """카메라의 MJPEG 라이브 스트림을 트랜스코딩 없이 그대로 프록시한다."""
    camera, nvr = _get_camera_and_nvr_or_404(db, camera_id)
    client = build_nvr_client(nvr)
    try:
        mjpeg = await client.open_mjpeg_stream(camera.channel_no)
    except BaseException:
        await client.aclose()
        raise

    async def _body() -> AsyncIterator[bytes]:
        try:
            async for chunk in mjpeg.aiter_bytes():
                yield chunk
        finally:
            await mjpeg.aclose()
            await client.aclose()

    return StreamingResponse(_body(), media_type=mjpeg.content_type)


@router.get("/{camera_id}/live/hls")
async def get_camera_hls_playlist(
    camera_id: int,
    db: Session = Depends(get_db),
    build_nvr_client: NvrClientFactory = Depends(get_nvr_client_factory),
) -> Response:
    """카메라의 HLS 재생목록(.m3u8)을 그대로 프록시한다."""
    camera, nvr = _get_camera_and_nvr_or_404(db, camera_id)
    client = build_nvr_client(nvr)
    try:
        playlist = await client.fetch_hls_playlist(camera.channel_no)
    finally:
        await client.aclose()
    return Response(content=playlist, media_type="application/vnd.apple.mpegurl")


@router.get("/{camera_id}/live/snapshot")
async def get_camera_snapshot(
    camera_id: int,
    db: Session = Depends(get_db),
    build_nvr_client: NvrClientFactory = Depends(get_nvr_client_factory),
) -> Response:
    """카메라의 JPEG 스냅샷 1장을 그대로 프록시한다."""
    camera, nvr = _get_camera_and_nvr_or_404(db, camera_id)
    client = build_nvr_client(nvr)
    try:
        image = await client.get_snapshot(camera.channel_no)
    finally:
        await client.aclose()
    return Response(content=image, media_type="image/jpeg")
