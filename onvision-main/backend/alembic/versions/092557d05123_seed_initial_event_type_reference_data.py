"""seed initial event_type reference data

이벤트 유형 코드 기준 데이터를 등록하는 데이터 마이그레이션이다.

is_active는 컬럼 기본값(false)을 그대로 사용한다 — 평소에는 이벤트 유형 전체를 꺼둔
상태로 두고, 현장 점검·검증 시에만 담당자가 담당 유형을 true로 전환한다.
detection_timeout_sec(기본 5초)/notify_interval_sec(기본 3초)도 아직 임시값이며
실제 튜닝 후 확정할 예정이므로 여기서는 컬럼 기본값을 그대로 둔다.

Revision ID: 092557d05123
Revises: 47ab24c3403a
Create Date: 2026-08-05 04:27:43.178495

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "092557d05123"
down_revision: str | Sequence[str] | None = "47ab24c3403a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

event_type_table = sa.table(
    "event_type",
    sa.column("event_type_code", sa.String),
    sa.column("event_type_name", sa.String),
    sa.column("description", sa.String),
)

SEED_ROWS = [
    {
        "event_type_code": "VIRTUAL_FENCE",
        "event_type_name": "가상펜스 침입",
        "description": (
            "폴리곤 구역 침입 감지(내부=DANGER, 경계 바깥 warning_margin_px 이내=WARNING)"
        ),
    },
    {
        "event_type_code": "FALL_DOWN",
        "event_type_name": "전도",
        "description": "작업자 쓰러짐(전도) 감지. 구역 불필요, 카메라 전체 기반",
    },
    {
        "event_type_code": "PPE_HELMET_MISSING",
        "event_type_name": "안전모 미착용",
        "description": "안전모(헬멧) 미착용 감지. 구역 불필요, 카메라 전체 기반",
    },
    {
        "event_type_code": "PPE_BELT_MISSING",
        "event_type_name": "안전벨트 미착용",
        "description": "안전벨트(안전대) 미착용 감지. 구역 불필요, 카메라 전체 기반",
    },
    {
        "event_type_code": "PPE_HOOK_MISSING",
        "event_type_name": "안전고리 미체결",
        "description": "안전고리(추락방지용 고리) 미체결 감지. 구역 불필요, 카메라 전체 기반",
    },
    {
        "event_type_code": "PPE_SHOES_MISSING",
        "event_type_name": "안전화 미착용",
        "description": "안전화 미착용 감지. 구역 불필요, 카메라 전체 기반",
    },
    {
        "event_type_code": "COLLISION_RISK",
        "event_type_name": "충돌위험",
        "description": "작업자-지게차 등 충돌위험 감지(이벤트당 슬롯 2건 이상 원칙)",
    },
    {
        "event_type_code": "DOOR_OPEN",
        "event_type_name": "문 열림",
        "description": "문이 열려있는 상태를 위험 상태로 간주해 감지(닫힘=정상, 이벤트 없음)",
    },
    {
        "event_type_code": "HIGH_TEMP",
        "event_type_name": "이상고온",
        "description": (
            "열화상 카메라로 산출한 설비 표면온도가 threshold_setting 임계값을 벗어나면 감지"
        ),
    },
]


def upgrade() -> None:
    """Upgrade schema."""
    op.bulk_insert(event_type_table, SEED_ROWS)


def downgrade() -> None:
    """Downgrade schema."""
    codes = ", ".join(f"'{row['event_type_code']}'" for row in SEED_ROWS)
    op.execute(f"DELETE FROM event_type WHERE event_type_code IN ({codes})")
