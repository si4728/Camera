"""마크로버 이벤트 API 전송(START/ONGOING/END) + `event_send_log` 기록.

전송 실패 시 재시도하지 않는다(네트워크 문제로 간주, DB 설계서 정책). 성공/실패
여부와 무관하게 항상 `event_send_log`에 한 행을 남기는 것이 이 모듈의 핵심 책임이다
— `event_send_log`가 마크로버 전송 상태의 유일한 소스이기 때문이다(`db/models.py`
참고).

ONGOING은 `event_type.notify_interval_sec`(초) 간격보다 자주 보내지 않는다 — 감지
루프(`general_camera_processing.py`, `thermal_camera_processing.py`)는 프레임마다
재감지되는 대로 곧바로 이 함수를 호출하므로, 간격 제한이 없으면 카메라 프레임 속도
그대로 마크로버에 알림이 쏟아진다. 이 간격 제한은 START/END에는 적용하지 않는다 —
START는 최초 알림이라 즉시 보내야 하고, END는 상태 종료를 알리는 단발성 이벤트라
지연 없이 보내야 한다.
"""

from datetime import datetime
from decimal import Decimal

import httpx2
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import Event, EventSendLog
from app.services.event.markrover_formatter import format_markrover_event, format_thermal_event

logger = get_logger(__name__)

_STANDARD_EVENT_PATH = "/mkv1/rcv/event"
_THERMAL_EVENT_PATH = "/mkv1/rcv/thermal"


def _last_sent_at(db: Session, event_id: int) -> datetime | None:
    """이 이벤트에 대해 가장 최근에 시도한 전송 시각을 반환한다(성공/실패 무관, 이력 없으면 None).

    `event_send_log.idx_event_send_log_event_sent(event_id, sent_at DESC)` 인덱스를
    그대로 활용한다. 실패한 시도도 "마지막 접촉 시각"으로 쳐서 간격 계산에 포함한다 —
    재시도 정책이 없으므로(모듈 docstring 참고) 실패했다고 곧바로 다시 보내면 안 된다.
    """
    stmt = (
        select(EventSendLog.sent_at)
        .where(EventSendLog.event_id == event_id)
        .order_by(EventSendLog.sent_at.desc())
        .limit(1)
    )
    return db.execute(stmt).scalars().first()


def _should_skip_ongoing(db: Session, event: Event, now: datetime) -> bool:
    """ONGOING 전송을 `event_type.notify_interval_sec` 간격보다 자주 보내지 않게 막는다.

    이력이 없으면(이번이 이 이벤트의 첫 전송 시도) 당연히 막지 않는다 — 정상적인
    흐름에서는 START가 먼저 기록을 남기므로 이 경로를 탈 일은 거의 없지만, 방어적으로
    처리한다.
    """
    last_sent_at = _last_sent_at(db, event.event_id)
    if last_sent_at is None:
        return False
    elapsed_sec = (now - last_sent_at).total_seconds()
    return elapsed_sec < event.event_type.notify_interval_sec


def _record_send_log(
    db: Session,
    *,
    event_id: int,
    send_type: str,
    risk_level: str | None,
    send_status: str,
    http_status_code: int | None,
    response_body: str | None,
) -> EventSendLog:
    log = EventSendLog(
        event_id=event_id,
        send_type=send_type,
        send_status=send_status,
        risk_level=risk_level,
        http_status_code=http_status_code,
        response_body=response_body,
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    return log


def send_event(
    db: Session,
    event: Event,
    send_type: str,
    *,
    transport: httpx2.BaseTransport | None = None,
    now: datetime | None = None,
) -> EventSendLog | None:
    """표준 이벤트 API로 이벤트를 전송한다(HIGH_TEMP 제외 8종, START/ONGOING/END).

    ONGOING이 `event_type.notify_interval_sec` 간격 내에 다시 들어오면 API 호출도,
    `event_send_log` 기록도 하지 않고 None을 반환한다(모듈 docstring 참고). START/END는
    이 제한과 무관하게 항상 전송한다.
    """
    now = now or datetime.now()
    if send_type == "ONGOING" and _should_skip_ongoing(db, event, now):
        logger.debug(
            "ONGOING 알림 간격(%s초) 미도달로 전송 건너뜀: event_id=%s",
            event.event_type.notify_interval_sec,
            event.event_id,
        )
        return None

    settings = get_settings()
    payload = format_markrover_event(event, send_type)

    if not settings.markrover_api_base_url:
        logger.warning(
            "markrover_api_base_url이 설정되지 않아 이벤트 전송을 건너뜁니다: "
            "event_id=%s, send_type=%s",
            event.event_id,
            send_type,
        )
        return _record_send_log(
            db,
            event_id=event.event_id,
            send_type=send_type,
            risk_level=event.risk_level,
            send_status="FAILED",
            http_status_code=None,
            response_body="MARKROVER_API_BASE_URL이 설정되지 않음(이벤트 API 정의서 미수령)",
        )

    try:
        with httpx2.Client(
            base_url=settings.markrover_api_base_url,
            auth=httpx2.BasicAuth(settings.markrover_api_username, settings.markrover_api_password),
            timeout=settings.markrover_api_timeout_sec,
            verify=settings.markrover_api_verify_ssl,
            transport=transport,
        ) as client:
            response = client.post(_STANDARD_EVENT_PATH, json=payload)
            response.raise_for_status()
    except httpx2.HTTPError as exc:
        logger.warning(
            "마크로버 이벤트 전송 실패(재시도 없음): event_id=%s, send_type=%s, %s",
            event.event_id,
            send_type,
            exc,
        )
        status_code = exc.response.status_code if isinstance(exc, httpx2.HTTPStatusError) else None
        return _record_send_log(
            db,
            event_id=event.event_id,
            send_type=send_type,
            risk_level=event.risk_level,
            send_status="FAILED",
            http_status_code=status_code,
            response_body=str(exc),
        )

    logger.info(
        "위험 이벤트 %s 전송 완료: event_id=%s, event_type_code=%s, camera_id=%s, zone_id=%s, "
        "risk_level=%s",
        send_type,
        event.event_id,
        event.event_type_code,
        event.camera_id,
        event.zone_id,
        event.risk_level,
    )
    return _record_send_log(
        db,
        event_id=event.event_id,
        send_type=send_type,
        risk_level=event.risk_level,
        send_status="SENT",
        http_status_code=response.status_code,
        response_body=response.text,
    )


def send_thermal_event(
    db: Session,
    event: Event,
    send_type: str,
    *,
    event_val: Decimal,
    transport: httpx2.BaseTransport | None = None,
    now: datetime | None = None,
) -> EventSendLog | None:
    """HIGH_TEMP 전용 온도 API로 이벤트를 전송한다.

    ONGOING 간격 제한은 `send_event()`와 동일한 정책을 따른다(`_should_skip_ongoing()`
    참고) — HIGH_TEMP도 `event_type` 행 하나를 갖고 있어 자체 `notify_interval_sec`
    값을 쓴다.
    """
    now = now or datetime.now()
    if send_type == "ONGOING" and _should_skip_ongoing(db, event, now):
        logger.debug(
            "ONGOING 온도 알림 간격(%s초) 미도달로 전송 건너뜀: event_id=%s",
            event.event_type.notify_interval_sec,
            event.event_id,
        )
        return None

    settings = get_settings()
    payload = format_thermal_event(event, send_type, event_val=event_val)

    if not settings.markrover_api_base_url:
        logger.warning(
            "markrover_api_base_url이 설정되지 않아 온도 이벤트 전송을 건너뜁니다: event_id=%s",
            event.event_id,
        )
        return _record_send_log(
            db,
            event_id=event.event_id,
            send_type=send_type,
            risk_level=None,
            send_status="FAILED",
            http_status_code=None,
            response_body="MARKROVER_API_BASE_URL이 설정되지 않음",
        )

    try:
        with httpx2.Client(
            base_url=settings.markrover_api_base_url,
            auth=httpx2.BasicAuth(settings.markrover_api_username, settings.markrover_api_password),
            timeout=settings.markrover_api_timeout_sec,
            verify=settings.markrover_api_verify_ssl,
            transport=transport,
        ) as client:
            response = client.post(_THERMAL_EVENT_PATH, json=payload)
            response.raise_for_status()
    except httpx2.HTTPError as exc:
        logger.warning(
            "마크로버 온도 이벤트 전송 실패(재시도 없음): event_id=%s, %s", event.event_id, exc
        )
        status_code = exc.response.status_code if isinstance(exc, httpx2.HTTPStatusError) else None
        return _record_send_log(
            db,
            event_id=event.event_id,
            send_type=send_type,
            risk_level=None,
            send_status="FAILED",
            http_status_code=status_code,
            response_body=str(exc),
        )

    logger.info(
        "온도 이벤트 %s 전송 완료: event_id=%s, event_type_code=%s, camera_id=%s, zone_id=%s, "
        "measured_value=%s",
        send_type,
        event.event_id,
        event.event_type_code,
        event.camera_id,
        event.zone_id,
        event_val,
    )
    return _record_send_log(
        db,
        event_id=event.event_id,
        send_type=send_type,
        risk_level=None,
        send_status="SENT",
        http_status_code=response.status_code,
        response_body=response.text,
    )
