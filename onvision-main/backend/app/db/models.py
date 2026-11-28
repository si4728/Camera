"""SQLAlchemy ORM 모델 정의."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    TIMESTAMP,
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# --- ENUM 타입 (초기 마이그레이션에서 CREATE TYPE으로 이미 생성됨) ---
camera_type_enum = ENUM("GENERAL", "THERMAL", name="camera_type_enum")
event_status_enum = ENUM("ONGOING", "ENDED", name="event_status_enum")
object_type_enum = ENUM("PERSON", "FORKLIFT", "DOOR", "EQUIPMENT", name="object_type_enum")
send_type_enum = ENUM("START", "ONGOING", "END", name="send_type_enum")
send_status_enum = ENUM("SENT", "FAILED", name="send_status_enum")
risk_level_enum = ENUM("WARNING", "DANGER", name="risk_level_enum")


class Base(DeclarativeBase):
    pass


class NvrInfo(Base):
    """NVR(엠스톤 DVR) 연동 접속 정보."""

    __tablename__ = "nvr_info"
    __table_args__ = {"comment": "NVR(엠스톤 DVR) 연동 접속 정보"}

    nvr_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    nvr_name: Mapped[str] = mapped_column(String(100), nullable=False)
    ip_address: Mapped[str] = mapped_column(String(45), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    account_id: Mapped[str] = mapped_column(String(100), nullable=False)
    account_password: Mapped[str] = mapped_column(String(500), nullable=False)
    api_base_url: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=func.now()
    )

    cameras: Mapped[list["Camera"]] = relationship(back_populates="nvr")


class Camera(Base):
    """카메라 마스터(일반/열화상)."""

    __tablename__ = "camera"
    __table_args__ = (
        UniqueConstraint("nvr_id", "channel_no", name="uq_camera_channel"),
        UniqueConstraint("eq_id", name="uq_camera_eq_id"),
        {"comment": "카메라 마스터(일반/열화상)"},
    )

    camera_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    nvr_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("nvr_info.nvr_id"), nullable=False)
    channel_no: Mapped[int] = mapped_column(Integer, nullable=False)
    camera_name: Mapped[str] = mapped_column(String(100), nullable=False)
    camera_type: Mapped[str] = mapped_column(camera_type_enum, nullable=False)
    eq_id: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        comment=(
            "마크로버 이벤트 API의 EQ_ID(설비번호)로 전송할 고정 식별자"
            "(예: CCNO-001 일반, CCTM-001 열화상). camera_id와 달리 DB를 다시 "
            "만들어도 바뀌지 않아야 하므로 사람이 직접 입력한다"
        ),
    )
    install_location: Mapped[str | None] = mapped_column(String(255))
    screen_width: Mapped[int] = mapped_column(
        Integer, nullable=False, comment="좌표 기준 화면 가로 크기(px)"
    )
    screen_height: Mapped[int] = mapped_column(
        Integer, nullable=False, comment="좌표 기준 화면 세로 크기(px)"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    nvr: Mapped["NvrInfo"] = relationship(back_populates="cameras")
    zones: Mapped[list["Zone"]] = relationship(back_populates="camera")
    events: Mapped[list["Event"]] = relationship(back_populates="camera")
    threshold_settings: Mapped[list["ThresholdSetting"]] = relationship(back_populates="camera")


class Zone(Base):
    """카메라별 구역/RoI 설정.

    형태(사각형/다각형) 구분 없이 폴리곤 좌표 배열로만 표현. 가상펜스도 폴리곤 1개만
    필요(경고 판정은 zone_event_type.warning_margin_px로 처리).
    """

    __tablename__ = "zone"
    __table_args__ = (
        CheckConstraint(
            "jsonb_array_length(polygon_points) >= 3", name="chk_zone_polygon_min_points"
        ),
        Index("idx_zone_polygon_points", "polygon_points", postgresql_using="gin"),
        {
            "comment": (
                "카메라별 구역/RoI 설정. 형태(사각형/다각형) 구분 없이 폴리곤 좌표 배열로만 "
                "표현. 가상펜스도 폴리곤 1개만 필요(경고 판정은 zone_event_type.warning_margin_px로 처리)"  # noqa: E501
            )
        },
    )

    zone_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    camera_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("camera.camera_id"), nullable=False
    )
    zone_name: Mapped[str] = mapped_column(String(100), nullable=False)
    polygon_points: Mapped[dict | list] = mapped_column(
        JSONB,
        nullable=False,
        comment=(
            "꼭짓점 좌표 배열(JSON). JSON 배열은 원소 순서를 보장하므로 배열 위치가 곧 "
            "꼭짓점 순서이며 별도 order 필드는 두지 않음. SQL에서 순서가 필요하면 "
            "jsonb_array_elements(polygon_points) WITH ORDINALITY 사용"
        ),
    )
    screen_width: Mapped[int] = mapped_column(Integer, nullable=False)
    screen_height: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    camera: Mapped["Camera"] = relationship(back_populates="zones")
    zone_event_types: Mapped[list["ZoneEventType"]] = relationship(back_populates="zone")
    events: Mapped[list["Event"]] = relationship(back_populates="zone")
    threshold_settings: Mapped[list["ThresholdSetting"]] = relationship(back_populates="zone")


class EventType(Base):
    """이벤트 유형 코드 - 점검용 전역 온오프, 종료/알림 타이밍 정의.

    객체 관계 유형(SINGLE/MULTI), 최소 슬롯 수, 구역 필요 여부는 유형별 고정값이라
    애플리케이션 코드 상수로 관리(DB 컬럼 아님). 마크로버 전송 코드는 event_type_code를
    그대로 사용.
    """

    __tablename__ = "event_type"
    __table_args__ = (
        CheckConstraint("detection_timeout_sec > 0", name="chk_event_type_timeout_positive"),
        CheckConstraint("notify_interval_sec > 0", name="chk_event_type_interval_positive"),
        {
            "comment": (
                "이벤트 유형 코드 - 점검용 전역 온오프, 종료/알림 타이밍 정의. 객체 관계 "
                "유형(SINGLE/MULTI), 최소 슬롯 수, 구역 필요 여부는 유형별 고정값이라 "
                "애플리케이션 코드 상수로 관리(DB 컬럼 아님). 마크로버 전송 코드는 "
                "event_type_code를 그대로 사용"
            )
        },
    )

    event_type_code: Mapped[str] = mapped_column(String(30), primary_key=True)
    event_type_name: Mapped[str] = mapped_column(String(100), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=false(),
        comment=(
            "평소 false, 현장 점검/검증 시에만 담당자가 이벤트 유형 전체를 true로 전환"
            "(카메라/구역별 개별 제어는 지원하지 않음)"
        ),
    )
    detection_timeout_sec: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("5"),
        comment="마지막 감지 이후 이 시간(초) 동안 재감지가 없으면 이벤트 종료 처리",
    )
    notify_interval_sec: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("3"),
        comment="ONGOING 상태 동안 마크로버에 반복 알림을 보낼 간격(초)",
    )
    description: Mapped[str | None] = mapped_column(String(255))

    zone_event_types: Mapped[list["ZoneEventType"]] = relationship(back_populates="event_type")
    events: Mapped[list["Event"]] = relationship(back_populates="event_type")


class ZoneEventType(Base):
    """구역-감지기능 다대다 매핑. 한 구역에 여러 기능을 동시에 적용할 수 있음.

    구역이 필요한 유형만 등록 대상(애플리케이션 코드에서 판단). 전역 온/오프는
    event_type.is_active가, 구역별 개별 온/오프는 이 테이블의 is_active가 담당하며
    둘은 AND 조건으로 함께 적용된다.
    """

    __tablename__ = "zone_event_type"
    __table_args__ = (
        CheckConstraint(
            "warning_margin_px IS NULL OR warning_margin_px > 0",
            name="chk_zone_event_type_margin_positive",
        ),
        {
            "comment": (
                "구역-감지기능 다대다 매핑. 한 구역에 여러 기능을 동시에 적용할 수 있음. "
                "구역이 필요한 유형만 등록 대상(애플리케이션 코드에서 판단). 전역 온/오프는 "
                "event_type.is_active가, 구역별 개별 온/오프는 이 테이블의 is_active가 "
                "담당하며 둘은 AND 조건으로 함께 적용된다"
            )
        },
    )

    zone_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("zone.zone_id", ondelete="CASCADE"), primary_key=True
    )
    event_type_code: Mapped[str] = mapped_column(
        String(30), ForeignKey("event_type.event_type_code"), primary_key=True
    )
    warning_margin_px: Mapped[int | None] = mapped_column(
        Integer,
        comment=(
            "VIRTUAL_FENCE 매핑에만 사용, 그 외 유형은 NULL. 구역 경계로부터 바깥쪽 이 "
            "픽셀 거리 이내는 WARNING, 폴리곤 내부는 DANGER로 비전 AI 엔진이 판정"
        ),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=true(),
        comment=(
            "구역별 개별 온/오프 스위치(기본 true). event_type.is_active(전역)와 별개로, "
            "실제 감지 동작은 두 값 모두 true일 때만 성립"
        ),
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
        comment="is_active 토글 또는 warning_margin_px 변경 시점 추적용",
    )

    zone: Mapped["Zone"] = relationship(back_populates="zone_event_types")
    event_type: Mapped["EventType"] = relationship(back_populates="zone_event_types")


class ThresholdSetting(Base):
    """마크로버 API로 수신한 설비 표면온도 임계값 설정.

    다른 임계값 유형/출처가 없어 threshold_type·source 컬럼은 두지 않음. 값 변경
    시에도 이력 보존을 위해 하드 삭제하지 않고 is_active로 비활성화.
    """

    __tablename__ = "threshold_setting"
    __table_args__ = (
        CheckConstraint(
            "min_threshold_value IS NOT NULL OR max_threshold_value IS NOT NULL",
            name="chk_threshold_setting_min_or_max_required",
        ),
        CheckConstraint(
            "min_threshold_value IS NULL OR max_threshold_value IS NULL "
            "OR min_threshold_value <= max_threshold_value",
            name="chk_threshold_setting_min_max_order",
        ),
        CheckConstraint(
            "min_threshold_value IS NULL "
            "OR (min_threshold_value >= -20 AND min_threshold_value <= 150)",
            name="chk_threshold_setting_min_within_camera_range",
        ),
        CheckConstraint(
            "max_threshold_value IS NULL "
            "OR (max_threshold_value >= -20 AND max_threshold_value <= 150)",
            name="chk_threshold_setting_max_within_camera_range",
        ),
        {
            "comment": (
                "마크로버 API로 수신한 설비 표면온도 임계값 설정. 다른 임계값 유형/출처가 없어 "
                "threshold_type·source 컬럼은 두지 않음. 값 변경 시에도 이력 보존을 위해 하드 "
                "삭제하지 않고 is_active로 비활성화. 단일 threshold_value 대신 min/max 두 "
                "컬럼으로 분리해 상한/하한 중 어느 쪽이든(또는 둘 다) 표현 가능하도록 함"
                "min/max 모두 카메라(열화상) 측정 가능 범위(-20~150℃)로 제한됨"
            )
        },
    )

    threshold_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    camera_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("camera.camera_id"))
    zone_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("zone.zone_id"))
    min_threshold_value: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 2),
        comment=(
            "하한 임계값(이 값 미만이면 경고). NULL이면 하한 미검사. max_threshold_value와 "
            "최소 하나는 값이 있어야 함(chk_threshold_setting_min_or_max_required)"
            "-20~150℃ 범위 내여야 함(chk_threshold_setting_min_within_camera_range)"
        ),
    )
    max_threshold_value: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 2),
        comment=(
            "상한 임계값(이 값 초과면 경고). NULL이면 상한 미검사. min_threshold_value와 "
            "최소 하나는 값이 있어야 함(chk_threshold_setting_min_or_max_required)"
            "-20~150℃ 범위 내여야 함(chk_threshold_setting_max_within_camera_range)"
        ),
    )
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP,
        nullable=False,
        server_default=func.now(),
        comment=(
            "등록일시이자 적용 시작 시각(마크로버 API 값 수신 즉시 적용되어 effective_from을 "
            "별도로 두지 않음)"
        ),
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    camera: Mapped["Camera | None"] = relationship(back_populates="threshold_settings")
    zone: Mapped["Zone | None"] = relationship(back_populates="threshold_settings")
    events: Mapped[list["Event"]] = relationship(back_populates="threshold_setting")


class Event(Base):
    """감지 이벤트 이력.

    객체 트래킹 미수행으로 재감지가 끊기면(event_type.detection_timeout_sec 경과)
    종료 처리. ONGOING 반복 알림은 event_type.notify_interval_sec 간격을 지켜야
    하므로 last_notified_at으로 마지막 알림 시각을 추적한다. 마크로버 전송 상태는
    이 테이블에 두지 않고 event_send_log가 유일한 소스.
    """

    __tablename__ = "event"
    __table_args__ = (
        CheckConstraint(
            "(event_status = 'ONGOING' AND ended_at IS NULL) OR "
            "(event_status = 'ENDED' AND ended_at IS NOT NULL)",
            name="chk_event_status_ended_at",
        ),
        Index("idx_event_started_at", "started_at"),
        Index("idx_event_camera_id", "camera_id"),
        Index("idx_event_status", "event_status"),
        {
            "comment": (
                "감지 이벤트 이력. 객체 트래킹 미수행으로 재감지가 끊기면"
                "(event_type.detection_timeout_sec 경과) 종료 처리. 마크로버 전송 상태는 "
                "이 테이블에 두지 않고 event_send_log가 유일한 소스"
            )
        },
    )

    event_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_type_code: Mapped[str] = mapped_column(
        String(30), ForeignKey("event_type.event_type_code"), nullable=False
    )
    camera_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("camera.camera_id"), nullable=False
    )
    zone_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("zone.zone_id"))
    threshold_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("threshold_setting.threshold_id")
    )
    started_at: Mapped[datetime] = mapped_column(TIMESTAMP, nullable=False)
    last_detected_at: Mapped[datetime] = mapped_column(
        TIMESTAMP,
        nullable=False,
        comment="동일 조건이 마지막으로 재확인된 시각(타임아웃 판정 기준)",
    )
    last_notified_at: Mapped[datetime] = mapped_column(
        TIMESTAMP,
        nullable=False,
        comment=(
            "마크로버에 START/ONGOING 알림을 실제로 보낸 마지막 시각"
            "(event_type.notify_interval_sec 간격 판정 기준). 알림을 보내지 않고 "
            "건너뛴 재감지는 이 값을 갱신하지 않는다"
        ),
    )
    ended_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP, comment="이벤트 종료 시각(NULL이면 진행중)"
    )
    event_status: Mapped[str] = mapped_column(
        event_status_enum, nullable=False, server_default=text("'ONGOING'")
    )
    risk_level: Mapped[str | None] = mapped_column(
        risk_level_enum,
        comment=(
            "WARNING/DANGER(가상펜스 전용, 그 외 NULL). 생성 시점 고정값이 아니라 재감지마다 "
            "갱신되는 현재 위험도. 폴리곤 내부=DANGER, warning_margin_px 이내=WARNING"
        ),
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=func.now()
    )

    event_type: Mapped["EventType"] = relationship(back_populates="events")
    camera: Mapped["Camera"] = relationship(back_populates="events")
    zone: Mapped["Zone | None"] = relationship(back_populates="events")
    threshold_setting: Mapped["ThresholdSetting | None"] = relationship(back_populates="events")
    event_objects: Mapped[list["EventObject"]] = relationship(
        back_populates="event", cascade="all, delete-orphan"
    )
    send_logs: Mapped[list["EventSendLog"]] = relationship(
        back_populates="event", cascade="all, delete-orphan"
    )


class EventObject(Base):
    """이벤트 내 감지 슬롯.

    객체 트래킹을 하지 않으므로 이벤트 범위 내에서만 유효. 충돌위험은 event_id당 2건
    이상, 그 외는 1건이 원칙(고정값, 애플리케이션 코드에서 검증). 슬롯 간 역할 구분 없음.
    """

    __tablename__ = "event_object"
    __table_args__ = (
        Index("idx_event_object_event_id", "event_id"),
        {
            "comment": (
                "이벤트 내 감지 슬롯. 객체 트래킹을 하지 않으므로 이벤트 범위 내에서만 "
                "유효. 충돌위험은 event_id당 2건 이상, 그 외는 1건이 원칙(고정값, "
                "애플리케이션 코드에서 검증). 슬롯 간 역할 구분 없음"
            )
        },
    )

    event_object_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("event.event_id", ondelete="CASCADE"), nullable=False
    )
    object_type_code: Mapped[str] = mapped_column(object_type_enum, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=func.now()
    )

    event: Mapped["Event"] = relationship(back_populates="event_objects")
    positions: Mapped[list["EventObjectPosition"]] = relationship(
        back_populates="event_object", cascade="all, delete-orphan"
    )


class EventObjectPosition(Base):
    """이벤트 내 감지 슬롯의 위치 이력(진행 중 반복 감지될 때마다 스냅샷 추가, 1:N)."""

    __tablename__ = "event_object_position"
    __table_args__ = (
        CheckConstraint("width IS NULL OR width > 0", name="chk_position_width_positive"),
        CheckConstraint("height IS NULL OR height > 0", name="chk_position_height_positive"),
        CheckConstraint(
            "confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 1)",
            name="chk_position_confidence_range",
        ),
        Index("idx_event_object_position_captured", "event_object_id", "captured_at"),
        {
            "comment": (
                "이벤트 내 감지 슬롯의 위치 이력(진행 중 반복 감지될 때마다 스냅샷 추가, 1:N)"
            )
        },
    )

    position_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_object_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("event_object.event_object_id", ondelete="CASCADE"), nullable=False
    )
    captured_at: Mapped[datetime] = mapped_column(TIMESTAMP, nullable=False)
    pos_x: Mapped[int | None] = mapped_column(
        Integer,
        comment=(
            "일반 카메라 기반 감지(PERSON/FORKLIFT 등)는 항상 값이 있어야 한다. "
            "열화상(EQUIPMENT), 문 개폐(DOOR)는 추적된 바운딩박스가 없어 NULL — DB 제약이"
            " 아니라 애플리케이션 코드(app.services.event.position)에서 강제한다"
        ),
    )
    pos_y: Mapped[int | None] = mapped_column(Integer)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    screen_width: Mapped[int] = mapped_column(
        Integer, nullable=False, comment="이 좌표의 기준 화면 가로 크기(px)"
    )
    screen_height: Mapped[int] = mapped_column(
        Integer, nullable=False, comment="이 좌표의 기준 화면 세로 크기(px)"
    )
    confidence_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    measured_value: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 2),
        comment=(
            "설비 표면온도 측정값(℃). 열화상(HIGH_TEMP) 이벤트에서만 값이 있고 그 외"
            " 이벤트 타입은 NULL(DB 제약이 아니라 애플리케이션 코드(vision_ai)에서"
            " HIGH_TEMP 이벤트 생성 시 값 존재를 보장한다)"
        ),
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=func.now()
    )

    event_object: Mapped["EventObject"] = relationship(back_populates="positions")


class EventSendLog(Base):
    """이벤트 생명주기별 마크로버 전송 이력(시작/진행중 주기/종료).

    전송 실패 시 재시도하지 않음(네트워크 문제로 간주). 이 테이블이 마크로버 전송
    상태의 유일한 진실.
    """

    __tablename__ = "event_send_log"
    __table_args__ = (
        Index("idx_event_send_log_event_sent", "event_id", text("sent_at DESC")),
        {
            "comment": (
                "이벤트 생명주기별 마크로버 전송 이력(시작/진행중 주기/종료). 전송 실패 시 "
                "재시도하지 않음(네트워크 문제로 간주). 이 테이블이 마크로버 전송 상태의 "
                "유일한 진실"
            )
        },
    )

    send_log_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("event.event_id", ondelete="CASCADE"), nullable=False
    )
    send_type: Mapped[str] = mapped_column(send_type_enum, nullable=False)
    send_status: Mapped[str] = mapped_column(
        send_status_enum,
        nullable=False,
        comment=(
            "SENT(성공)/FAILED(실패). http_status_code만으로는 애매한 케이스(응답 자체를 "
            "못 받은 네트워크 오류 등)를 명확히 하기 위해 명시적으로 기록"
        ),
    )
    risk_level: Mapped[str | None] = mapped_column(
        risk_level_enum,
        comment="WARNING/DANGER(가상펜스 전용, 그 외 NULL). 이 알림을 보낸 순간의 event.risk_level 스냅샷",  # noqa: E501
    )
    sent_at: Mapped[datetime] = mapped_column(TIMESTAMP, nullable=False, server_default=func.now())
    http_status_code: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, nullable=False, server_default=func.now()
    )

    event: Mapped["Event"] = relationship(back_populates="send_logs")
