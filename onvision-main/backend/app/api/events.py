"""이벤트 이력 조회 API(관리자 화면용, 읽기 전용) + 이벤트 유형 on/off API
+ 랜덤 이벤트 발생 API.

이벤트 생성/갱신은 비전 AI 파이프라인이 `app/services/event/lifecycle.py`를 직접
호출해 처리하므로(HTTP API를 거치지 않음) 여기서는 조회 엔드포인트만 제공한다.

event_type.is_active(감지기능 전역 on/off)는 예외적으로 이 파일에서 수정
엔드포인트를 제공한다 - 온브랜딩 관리자 화면(설정)에서 현장 점검/검증 시에만
담당자가 직접 켜고 끄는 용도다.
"""

from fastapi import APIRouter, BackgroundTasks, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.db.models import Event, EventType
from app.db.session import get_db
from app.schemas.events import (
    EventDetailRead,
    EventRead,
    EventTypeRead,
    EventTypeUpdate,
    RandomEventAccepted,
    RandomEventCreate,
)
from app.services.event.lifecycle import get_event, list_events
from app.services.event.random_event import resolve_random_event_target, run_random_event

router = APIRouter(prefix="/api/events", tags=["events"])


@router.get("", response_model=list[EventRead])
def list_events_endpoint(
    camera_id: int | None = None,
    zone_id: int | None = None,
    event_type_code: str | None = None,
    event_status: str | None = None,
    db: Session = Depends(get_db),
) -> list[Event]:
    """이벤트 목록을 조회한다(관리자 화면용). 최근 시작한 이벤트가 먼저 온다."""
    return list_events(
        db,
        camera_id=camera_id,
        zone_id=zone_id,
        event_type_code=event_type_code,
        event_status=event_status,
    )


def _get_event_type_or_404(db: Session, event_type_code: str) -> EventType:
    event_type = db.get(EventType, event_type_code)
    if event_type is None:
        raise NotFoundError(f"event_type_code={event_type_code} not found")
    return event_type


# /types, /types/{code}는 반드시 /{event_id}보다 먼저 선언해야 함 - FastAPI는
# 라우트를 등록 순서대로 매칭하므로, /{event_id}가 먼저 있으면 "types"라는
# 문자열이 event_id(int)로 파싱되려다 실패해 422가 남(고정 경로가 항상 우선).
@router.get("/types", response_model=list[EventTypeRead])
def list_event_types(db: Session = Depends(get_db)) -> list[EventType]:
    """이벤트 유형 전체를 조회한다(설정 화면의 감지기능 on/off 목록용)."""
    return list(db.execute(select(EventType).order_by(EventType.event_type_code)).scalars().all())


@router.patch("/types/{event_type_code}", response_model=EventTypeRead)
def update_event_type(
    event_type_code: str, payload: EventTypeUpdate, db: Session = Depends(get_db)
) -> EventType:
    """이벤트 유형의 전역 on/off(is_active)를 수정한다."""
    event_type = _get_event_type_or_404(db, event_type_code)
    event_type.is_active = payload.is_active
    db.commit()
    db.refresh(event_type)
    return event_type


@router.get("/{event_id}", response_model=EventDetailRead)
def get_event_endpoint(event_id: int, db: Session = Depends(get_db)) -> Event:
    """이벤트 1건을 감지 슬롯·마크로버 전송 이력과 함께 조회한다."""
    return get_event(db, event_id)


@router.post("/random", response_model=RandomEventAccepted, status_code=status.HTTP_202_ACCEPTED)
def create_random_event_endpoint(
    payload: RandomEventCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> RandomEventAccepted:
    """테스트용 랜덤 이벤트를 발생시킨다(온브랜딩 관리자 화면 전용)."""
    camera, zone, threshold = resolve_random_event_target(
        db, payload.camera_id, payload.event_type_code
    )
    background_tasks.add_task(
        run_random_event,
        camera_id=camera.camera_id,
        event_type_code=payload.event_type_code,
        zone_id=zone.zone_id if zone is not None else None,
        threshold_id=threshold.threshold_id if threshold is not None else None,
        duration_sec=payload.duration_sec,
    )
    return RandomEventAccepted(
        camera_id=camera.camera_id,
        event_type_code=payload.event_type_code,
        zone_id=zone.zone_id if zone is not None else None,
        duration_sec=payload.duration_sec,
    )
