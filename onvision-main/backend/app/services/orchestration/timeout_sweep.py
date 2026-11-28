"""타임아웃으로 종료된 이벤트를 찾아 END 전송까지 처리한다."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import Event
from app.services.event.event_types import is_thermal_event
from app.services.event.lifecycle import close_timed_out_events
from app.services.event.markrover_client import send_event, send_thermal_event
from app.services.event.thermal_camera_formatter import latest_measured_value
from app.services.event.tracking import EventTrackRegistry, default_registry

logger = get_logger(__name__)


def _resolve_end_measured_value(event: Event) -> Decimal:
    """HIGH_TEMP END 전송에 실을 온도값을 결정한다."""
    measured_value = latest_measured_value(event)
    if measured_value is not None:
        return measured_value

    threshold = event.threshold_setting
    fallback = (
        (threshold.max_threshold_value or threshold.min_threshold_value) if threshold else None
    )
    if fallback is not None:
        logger.warning(
            "END 측정값 없음, 임계값으로 대체 전송: event_id=%s, fallback=%s",
            event.event_id,
            fallback,
        )
        return fallback

    logger.error(
        "END 측정값/임계값 모두 없음, 0으로 대체 전송(비정상 상태): event_id=%s",
        event.event_id,
    )
    return Decimal("0")


def _send_end(db: Session, event: Event) -> None:
    if is_thermal_event(event.event_type_code):
        measured_value = _resolve_end_measured_value(event)
        send_thermal_event(db, event, "END", event_val=measured_value)
    else:
        send_event(db, event, "END")


def close_and_send_timed_out_events(
    db: Session,
    *,
    now: datetime | None = None,
    registry: EventTrackRegistry = default_registry,
) -> list[Event]:
    """타임아웃된 ONGOING 이벤트를 ENDED로 닫고, 닫힌 이벤트마다 END를 전송한다."""
    closed_events = close_timed_out_events(db, now=now, registry=registry)

    for event in closed_events:
        try:
            _send_end(db, event)
        except Exception:  # noqa: BLE001 - 한 건 실패가 나머지 END 전송까지 막으면 안 됨
            db.rollback()
            logger.exception(
                "타임아웃 이벤트 END 전송 실패: event_id=%s, event_type_code=%s",
                event.event_id,
                event.event_type_code,
            )

    return closed_events
