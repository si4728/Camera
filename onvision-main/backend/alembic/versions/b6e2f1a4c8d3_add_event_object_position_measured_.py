"""add event_object_position measured_value column

Revision ID: b6e2f1a4c8d3
Revises: 9346a7b72d68
Create Date: 2026-08-09 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b6e2f1a4c8d3"
down_revision: str | Sequence[str] | None = "9346a7b72d68"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "event_object_position",
        sa.Column("measured_value", sa.Numeric(10, 2), nullable=True),
    )
    op.execute(
        "COMMENT ON COLUMN event_object_position.measured_value IS "
        "'설비 표면온도 측정값(℃). 열화상(HIGH_TEMP) 이벤트에서만 값이 있고 그 외 "
        "이벤트 타입은 NULL(DB 제약이 아니라 애플리케이션 코드(vision_ai)에서 "
        "HIGH_TEMP 이벤트 생성 시 값 존재를 보장한다)'"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("event_object_position", "measured_value")
