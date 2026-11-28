"""구역(zone) CRUD API, `zone_event_type` 다대다 매핑 API (구역별 개별 on/off 포함)."""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db.models import Zone, ZoneEventType
from app.db.session import get_db
from app.schemas.zones import (
    ZoneCreate,
    ZoneEventTypeCreate,
    ZoneEventTypeRead,
    ZoneEventTypeUpdate,
    ZoneRead,
    ZoneUpdate,
)
from app.services.zone.margin import (
    UNSET,
    create_zone_event_type,
    delete_zone_event_type,
    get_zone_event_type,
    list_zone_event_types,
    update_zone_event_type,
)
from app.services.zone.polygon import create_zone, delete_zone, get_zone, list_zones, update_zone

router = APIRouter(prefix="/api/zones", tags=["zones"])


# --- 구역(zone) CRUD ----------------------------------------------------------


@router.post("", response_model=ZoneRead, status_code=status.HTTP_201_CREATED)
def create_zone_endpoint(payload: ZoneCreate, db: Session = Depends(get_db)) -> Zone:
    """구역(폴리곤)을 신규 등록한다. 유효성 검증은 `services/zone/polygon.py` 참고."""
    return create_zone(
        db,
        camera_id=payload.camera_id,
        zone_name=payload.zone_name,
        polygon_points=payload.polygon_points,
        screen_width=payload.screen_width,
        screen_height=payload.screen_height,
        is_active=payload.is_active,
    )


@router.get("", response_model=list[ZoneRead])
def list_zones_endpoint(
    camera_id: int | None = None,
    is_active: bool | None = None,
    db: Session = Depends(get_db),
) -> list[Zone]:
    """구역 목록을 조회한다. `camera_id`를 주면 해당 카메라의 구역만 반환한다."""
    return list_zones(db, camera_id=camera_id, is_active=is_active)


@router.get("/{zone_id}", response_model=ZoneRead)
def get_zone_endpoint(zone_id: int, db: Session = Depends(get_db)) -> Zone:
    """구역 1건을 조회한다."""
    return get_zone(db, zone_id)


@router.patch("/{zone_id}", response_model=ZoneRead)
def update_zone_endpoint(zone_id: int, payload: ZoneUpdate, db: Session = Depends(get_db)) -> Zone:
    """구역을 부분 수정한다. 전달하지 않은 필드는 기존 값을 유지한다."""
    return update_zone(
        db,
        zone_id,
        zone_name=payload.zone_name,
        polygon_points=payload.polygon_points,
        screen_width=payload.screen_width,
        screen_height=payload.screen_height,
        is_active=payload.is_active,
    )


@router.delete("/{zone_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_zone_endpoint(zone_id: int, db: Session = Depends(get_db)) -> None:
    """구역을 삭제한다. 참조하는 이벤트/임계값이 남아 있으면 409(ConflictError)로 응답한다."""
    delete_zone(db, zone_id)


# --- 구역-감지기능 매핑(zone_event_type) --------------------------------------


@router.post(
    "/{zone_id}/event-types",
    response_model=ZoneEventTypeRead,
    status_code=status.HTTP_201_CREATED,
)
def create_zone_event_type_endpoint(
    zone_id: int, payload: ZoneEventTypeCreate, db: Session = Depends(get_db)
) -> ZoneEventType:
    """구역에 감지기능을 매핑하고(필요하면) 경고 마진(warning_margin_px)을 함께 설정한다."""
    return create_zone_event_type(
        db,
        zone_id=zone_id,
        event_type_code=payload.event_type_code,
        warning_margin_px=payload.warning_margin_px,
        is_active=payload.is_active,
    )


@router.get("/{zone_id}/event-types", response_model=list[ZoneEventTypeRead])
def list_zone_event_types_endpoint(
    zone_id: int, is_active: bool | None = None, db: Session = Depends(get_db)
) -> list[ZoneEventType]:
    """구역에 매핑된 감지기능 목록을 조회한다."""
    get_zone(db, zone_id)  # 존재하지 않는 zone_id는 빈 배열이 아니라 404로 응답한다.
    return list_zone_event_types(db, zone_id=zone_id, is_active=is_active)


@router.get("/{zone_id}/event-types/{event_type_code}", response_model=ZoneEventTypeRead)
def get_zone_event_type_endpoint(
    zone_id: int, event_type_code: str, db: Session = Depends(get_db)
) -> ZoneEventType:
    """구역-감지기능 매핑 1건을 조회한다."""
    return get_zone_event_type(db, zone_id, event_type_code)


@router.patch("/{zone_id}/event-types/{event_type_code}", response_model=ZoneEventTypeRead)
def update_zone_event_type_endpoint(
    zone_id: int,
    event_type_code: str,
    payload: ZoneEventTypeUpdate,
    db: Session = Depends(get_db),
) -> ZoneEventType:
    """구역-감지기능 매핑을 부분 수정한다(경고 마진 변경, 구역별 개별 on/off 포함).

    `warning_margin_px`를 요청 본문에서 생략하면 값을 바꾸지 않고, 명시적으로 `null`을
    보내면 마진을 해제한다 — `model_fields_set`으로 "생략"과 "명시적 null"을 구분해
    `margin.py`의 sentinel(`UNSET`)에 그대로 대응시킨다.
    """
    margin = payload.warning_margin_px if "warning_margin_px" in payload.model_fields_set else UNSET
    return update_zone_event_type(
        db, zone_id, event_type_code, warning_margin_px=margin, is_active=payload.is_active
    )


@router.delete("/{zone_id}/event-types/{event_type_code}", status_code=status.HTTP_204_NO_CONTENT)
def delete_zone_event_type_endpoint(
    zone_id: int, event_type_code: str, db: Session = Depends(get_db)
) -> None:
    """구역-감지기능 매핑을 삭제한다.

    설정(마진 등)을 보존한 채 일시적으로 끄고 싶다면 삭제 대신 PATCH로
    `is_active=false`를 보내는 것이 DB 설계서가 권장하는 방식이다.
    """
    delete_zone_event_type(db, zone_id, event_type_code)
