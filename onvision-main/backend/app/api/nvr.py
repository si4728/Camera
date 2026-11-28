"""NVR 접속정보(IP/포트/계정) 등록 API (`nvr_info`)."""

from fastapi import APIRouter, Depends, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError
from app.core.security import encrypt_secret
from app.db.models import NvrInfo
from app.db.session import get_db
from app.schemas.nvr import NvrCreate, NvrRead, NvrUpdate

router = APIRouter(prefix="/api/nvr", tags=["nvr"])


def _get_nvr_or_404(db: Session, nvr_id: int) -> NvrInfo:
    nvr = db.get(NvrInfo, nvr_id)
    if nvr is None:
        raise NotFoundError(f"nvr_id={nvr_id} not found")
    return nvr


@router.post("", response_model=NvrRead, status_code=status.HTTP_201_CREATED)
def create_nvr(payload: NvrCreate, db: Session = Depends(get_db)) -> NvrInfo:
    """NVR 접속정보를 신규 등록한다."""
    nvr = NvrInfo(
        nvr_name=payload.nvr_name,
        ip_address=payload.ip_address,
        port=payload.port,
        account_id=payload.account_id,
        account_password=encrypt_secret(payload.account_password),
        api_base_url=payload.api_base_url,
    )
    db.add(nvr)
    db.commit()
    db.refresh(nvr)
    return nvr


@router.get("", response_model=list[NvrRead])
def list_nvrs(db: Session = Depends(get_db)) -> list[NvrInfo]:
    """등록된 NVR 접속정보 전체를 조회한다."""
    return list(db.execute(select(NvrInfo).order_by(NvrInfo.nvr_id)).scalars().all())


@router.get("/{nvr_id}", response_model=NvrRead)
def get_nvr(nvr_id: int, db: Session = Depends(get_db)) -> NvrInfo:
    """NVR 접속정보 1건을 조회한다."""
    return _get_nvr_or_404(db, nvr_id)


@router.patch("/{nvr_id}", response_model=NvrRead)
def update_nvr(nvr_id: int, payload: NvrUpdate, db: Session = Depends(get_db)) -> NvrInfo:
    """NVR 접속정보를 부분 수정한다. 전달하지 않은 필드는 기존 값을 유지한다."""
    nvr = _get_nvr_or_404(db, nvr_id)

    updates = payload.model_dump(exclude_unset=True, exclude={"account_password"})
    for field, value in updates.items():
        setattr(nvr, field, value)
    if payload.account_password is not None:
        nvr.account_password = encrypt_secret(payload.account_password)

    db.commit()
    db.refresh(nvr)
    return nvr


@router.delete("/{nvr_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_nvr(nvr_id: int, db: Session = Depends(get_db)) -> None:
    """NVR 접속정보를 삭제한다.

    이 NVR에 매핑된 카메라(`camera.nvr_id`)가 남아있으면 FK 제약으로 삭제가 거부되며,
    이를 `ConflictError`(409)로 변환해 알린다 — 카메라 매핑을 먼저 해제/삭제해야 한다.
    """
    _get_nvr_or_404(db, nvr_id)
    try:
        db.execute(delete(NvrInfo).where(NvrInfo.nvr_id == nvr_id))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            f"nvr_id={nvr_id}에 매핑된 카메라가 있어 삭제할 수 없습니다. "
            "먼저 해당 카메라 매핑을 해제하세요."
        ) from exc
