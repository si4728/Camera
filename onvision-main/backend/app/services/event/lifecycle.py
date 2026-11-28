"""이벤트 생성/갱신, 활성화 여부(AND 조건) 검증, 타임아웃 기반 종료 판정.

동일 조건(같은 카메라·이벤트 유형·구역, 트래킹 대상이면 같은 track_id)에서 진행 중인
이벤트가 있으면 위험도·마지막 감지 시각만 갱신하고, 없으면 새 이벤트를 만든다
(위험도가 WARNING↔DANGER로 바뀌어도 이벤트를 분리하지 않는다).

좌표는 이미 픽셀 좌표로 변환되어 넘어온다고 가정한다 — 정규화(0~1) -> 픽셀 변환은
비전 AI 파이프라인이 이벤트 후보를 만드는 시점에 수행한다.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleViolationError, NotFoundError
from app.db.models import Event, EventObject, EventObjectPosition, EventType, ZoneEventType
from app.services.event.event_types import min_object_slots, requires_zone
from app.services.event.position import validate_position_required
from app.services.event.tracking import EventTrackRegistry, TrackKey, default_registry


@dataclass
class EventObjectInput:
    """이벤트 후보 하나에 포함된 감지 슬롯(대응 객체) 입력값.

    `object_type_code`는 `object_type_enum`(PERSON/FORKLIFT/DOOR/EQUIPMENT) 값이어야
    한다. 좌표(pos_x/pos_y/width/height)와 화면 크기(screen_width/screen_height)는
    `event_object_position` 컬럼과 동일한 픽셀 좌표계다.

    `pos_x`/`pos_y`/`width`/`height`는 EQUIPMENT(열화상)/DOOR(문 개폐)만 None을 쓸 수
    있다 — 추적된 바운딩박스가 없기 때문이다(`position.validate_position_required()`가
    그 외 object_type_code는 반드시 값이 있도록 강제한다). `measured_value`는 HIGH_TEMP
    이벤트(설비 표면온도)에서만 값이 있고, 그 외에는 항상 None이다.
    """

    object_type_code: str
    pos_x: int | None
    pos_y: int | None
    width: int | None
    height: int | None
    screen_width: int
    screen_height: int
    confidence_score: Decimal | None = None
    measured_value: Decimal | None = None


def _should_split_on_risk_change() -> bool:
    """위험도(WARNING/DANGER)가 바뀔 때 이벤트를 분리할지 여부."""
    return False


# --- 조회(관리자 화면 이벤트 이력 조회용) ----------------------------------------


def get_event(db: Session, event_id: int) -> Event:
    """이벤트 1건을 조회한다(감지 슬롯·전송 이력 포함). 없으면 `NotFoundError`(404)."""
    event = db.get(Event, event_id)
    if event is None:
        raise NotFoundError(f"event_id={event_id} not found")
    return event


def list_events(
    db: Session,
    *,
    camera_id: int | None = None,
    zone_id: int | None = None,
    event_type_code: str | None = None,
    event_status: str | None = None,
) -> list[Event]:
    """이벤트 목록을 조회한다(관리자 화면용). 최근 시작한 이벤트가 먼저 온다."""
    stmt = select(Event).order_by(Event.started_at.desc())
    if camera_id is not None:
        stmt = stmt.where(Event.camera_id == camera_id)
    if zone_id is not None:
        stmt = stmt.where(Event.zone_id == zone_id)
    if event_type_code is not None:
        stmt = stmt.where(Event.event_type_code == event_type_code)
    if event_status is not None:
        stmt = stmt.where(Event.event_status == event_status)
    return list(db.execute(stmt).scalars().all())


# --- 활성화 여부(AND 조건) 검증 --------------------------------------------------


def is_event_type_enabled(db: Session, event_type_code: str, zone_id: int | None) -> bool:
    """`event_type.is_active`(전역) + `zone_event_type.is_active`(구역별) AND 조건을
    검증한다.

    구역이 필요 없는 이벤트 유형(`requires_zone()`이 False)은 zone_event_type 매핑
    자체가 없는 것이 정상이므로 전역 스위치만 확인한다. 구역이 필요한 유형은
    `zone_id`가 주어졌을 때 그 구역에 매핑이 존재하고 두 `is_active`가 모두 true여야
    활성으로 본다 — 매핑이 없거나 `zone_id`가 없으면(설정 누락) 비활성으로 취급한다.
    """
    event_type = db.get(EventType, event_type_code)
    if event_type is None:
        raise NotFoundError(f"event_type_code={event_type_code} not found")
    if not event_type.is_active:
        return False

    if not requires_zone(event_type_code):
        return True

    if zone_id is None:
        return False

    mapping = db.get(ZoneEventType, (zone_id, event_type_code))
    return mapping is not None and mapping.is_active


# --- 이벤트 생성/갱신 ------------------------------------------------------------


def _get_ongoing_event(
    db: Session,
    *,
    camera_id: int,
    event_type_code: str,
    zone_id: int | None,
    track_id: int | None,
    registry: EventTrackRegistry,
) -> Event | None:
    """이번 감지와 같은 진행중(ONGOING) 이벤트가 있으면 찾아 반환한다.

    `track_id`가 있으면(비전 AI가 트래킹 ID를 부여한 유형) 런타임 레지스트리로
    먼저 조회한다 — 동일 폴리곤에 여러 명이 동시에 있어도 사람별로 이벤트를
    구분하기 위함이다. `track_id`가 없으면(감지 자체가 곧 이벤트인 유형, 또는
    COLLISION_RISK처럼 슬롯이 여러 개라 단일 track_id로 대표할 수 없는 유형) DB에서
    같은 camera_id/event_type_code/zone_id 조합의 ONGOING 이벤트를 그대로 찾는다.
    """
    if track_id is not None:
        key = TrackKey(camera_id, event_type_code, zone_id, track_id)
        event_id = registry.get(key)
        if event_id is None:
            return None
        event = db.get(Event, event_id)
        if event is not None and event.event_status == "ONGOING":
            return event
        registry.discard(key)
        return None

    stmt = select(Event).where(
        Event.camera_id == camera_id,
        Event.event_type_code == event_type_code,
        Event.zone_id == zone_id,
        Event.event_status == "ONGOING",
    )
    return db.execute(stmt).scalars().first()


def _record_objects(
    db: Session, event: Event, objects: Sequence[EventObjectInput], detected_at: datetime
) -> None:
    """감지 슬롯(`event_object`)과 위치 스냅샷(`event_object_position`)을 기록한다.

    진행 중인 이벤트를 재감지한 경우 슬롯을 새로 만들지 않고, `object_type_code`가
    같은 기존 슬롯에 순서대로 대응시켜 위치 스냅샷만 추가한다(슬롯 간 역할 구분이
    없다는 DB 설계 원칙을 그대로 따른다). 이전보다 같은 유형의 슬롯 수가 늘면(예:
    충돌 상대가 새로 잡힌 경우) 그만큼 새 슬롯을 만든다.

    슬롯을 쓰기 전에 `position.validate_position_required()`로 pos_x/pos_y/width/
    height 존재 여부를 검증한다(EQUIPMENT/DOOR만 위치 없이 허용).
    """
    existing_by_type: dict[str, list[EventObject]] = defaultdict(list)
    for event_object in event.event_objects:
        existing_by_type[event_object.object_type_code].append(event_object)

    consumed: dict[str, int] = defaultdict(int)
    for obj_input in objects:
        validate_position_required(
            obj_input.object_type_code,
            pos_x=obj_input.pos_x,
            pos_y=obj_input.pos_y,
            width=obj_input.width,
            height=obj_input.height,
        )

        bucket = existing_by_type[obj_input.object_type_code]
        index = consumed[obj_input.object_type_code]
        consumed[obj_input.object_type_code] += 1

        if index < len(bucket):
            event_object = bucket[index]
        else:
            event_object = EventObject(
                event_id=event.event_id, object_type_code=obj_input.object_type_code
            )
            db.add(event_object)
            db.flush()  # position이 참조할 event_object_id 채번

        db.add(
            EventObjectPosition(
                event_object_id=event_object.event_object_id,
                captured_at=detected_at,
                pos_x=obj_input.pos_x,
                pos_y=obj_input.pos_y,
                width=obj_input.width,
                height=obj_input.height,
                screen_width=obj_input.screen_width,
                screen_height=obj_input.screen_height,
                confidence_score=obj_input.confidence_score,
                measured_value=obj_input.measured_value,
            )
        )


def create_or_update_event(
    db: Session,
    *,
    event_type_code: str,
    camera_id: int,
    detected_at: datetime,
    objects: Sequence[EventObjectInput],
    zone_id: int | None = None,
    threshold_id: int | None = None,
    risk_level: str | None = None,
    track_id: int | None = None,
    registry: EventTrackRegistry = default_registry,
) -> tuple[Event, bool]:
    """이벤트를 생성하거나(진행중인 이벤트가 없으면), 갱신한다(있으면).

    호출 전에 `is_event_type_enabled()`로 활성화 여부를 확인하는 것은 호출하는 쪽
    (비전 AI 파이프라인 오케스트레이션)의 책임이다 — 이 함수는 "판정 결과를 기록"만
    담당하고 "판정을 할지 말지"는 다루지 않는다.

    반환값은 `(event, is_new)` 튜플이다. `is_new`가 True면 이번 호출로 새 이벤트가
    생성됐다는 뜻이고(오케스트레이션 계층이 마크로버로 send_type="START"를 보내야
    한다는 신호), False면 기존 진행중 이벤트를 갱신했다는 뜻이다(send_type="ONGOING").
    """
    min_slots = min_object_slots(event_type_code)
    if len(objects) < min_slots:
        raise BusinessRuleViolationError(
            f"{event_type_code}는 최소 {min_slots}개의 감지 슬롯이 필요합니다"
            f"(입력: {len(objects)}개)."
        )

    existing = _get_ongoing_event(
        db,
        camera_id=camera_id,
        event_type_code=event_type_code,
        zone_id=zone_id,
        track_id=track_id,
        registry=registry,
    )

    if existing is not None:
        existing.last_detected_at = detected_at
        if risk_level is not None and not _should_split_on_risk_change():
            existing.risk_level = risk_level
        _record_objects(db, existing, objects, detected_at)
        db.commit()
        db.refresh(existing)
        return existing, False

    event = Event(
        event_type_code=event_type_code,
        camera_id=camera_id,
        zone_id=zone_id,
        threshold_id=threshold_id,
        started_at=detected_at,
        last_detected_at=detected_at,
        last_notified_at=detected_at,
        event_status="ONGOING",
        risk_level=risk_level,
    )
    db.add(event)
    db.flush()  # event_object가 참조할 event_id 채번
    _record_objects(db, event, objects, detected_at)
    db.commit()
    db.refresh(event)

    if track_id is not None:
        registry.put(TrackKey(camera_id, event_type_code, zone_id, track_id), event.event_id)

    return event, True


# --- 알림 주기(notify_interval_sec) 제어 -----------------------------------------


def should_send_notification(event: Event, *, at: datetime, is_new: bool) -> bool:
    """이번 감지 시각(`at`) 기준으로 마크로버에 START/ONGOING 알림을 보내야 하는지
    판정한다.

    신규 이벤트(`is_new=True`)의 START는 항상 보낸다. 기존 이벤트를 갱신한
    ONGOING은 `event_type.notify_interval_sec` 간격을 지켜야 하므로, 마지막으로
    실제 알림을 보낸 시각(`event.last_notified_at`) 이후 그 간격이 지났을 때만
    True를 반환한다 — 매 프레임(재감지)마다 무조건 전송하지 않기 위한 판정이다.
    """
    if is_new:
        return True
    interval_sec = event.event_type.notify_interval_sec
    elapsed_sec = (at - event.last_notified_at).total_seconds()
    return elapsed_sec >= interval_sec


def mark_notified(db: Session, event: Event, at: datetime) -> None:
    """`should_send_notification()`이 True여서 실제로 알림을 보낸 뒤 호출한다.

    `event.last_notified_at`을 이번 감지 시각으로 갱신해, 다음 재감지 때
    간격을 다시 계산할 수 있게 한다. 알림을 보내지 않기로 한 경우에는 호출하지
    않는다(간격 판정 기준 시각이 그대로 유지돼야 하기 때문).
    """
    event.last_notified_at = at
    db.commit()
    db.refresh(event)


# --- 타임아웃 기반 종료 판정 ------------------------------------------------------


def close_timed_out_events(
    db: Session,
    *,
    now: datetime | None = None,
    registry: EventTrackRegistry = default_registry,
) -> list[Event]:
    """`event_type.detection_timeout_sec`가 지나도록 재감지가 없는 ONGOING 이벤트를
    ENDED로 전환한다.

    비전 AI 프레임 루프와는 별개로 주기적으로 호출되어야 한다(예: 백그라운드
    스케줄러) — 이 함수 자체는 순수하게 "지금 시점 기준으로 무엇을 닫을지"만
    판단하고 호출 주기는 다루지 않는다.
    """
    now = now or datetime.now()
    stmt = (
        select(Event, EventType.detection_timeout_sec)
        .join(EventType, Event.event_type_code == EventType.event_type_code)
        .where(Event.event_status == "ONGOING")
    )

    closed: list[Event] = []
    for event, timeout_sec in db.execute(stmt).all():
        elapsed_sec = (now - event.last_detected_at).total_seconds()
        if elapsed_sec >= timeout_sec:
            event.event_status = "ENDED"
            event.ended_at = now
            registry.discard_event(event.event_id)
            closed.append(event)

    if closed:
        db.commit()
        for event in closed:
            db.refresh(event)
    return closed
