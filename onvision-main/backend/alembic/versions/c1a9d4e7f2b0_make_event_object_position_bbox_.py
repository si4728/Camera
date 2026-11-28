"""make event_object_position pos_x/pos_y/width/height nullable

Revision ID: c1a9d4e7f2b0
Revises: b6e2f1a4c8d3
Create Date: 2026-08-09 01:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c1a9d4e7f2b0"
down_revision: str | Sequence[str] | None = "b6e2f1a4c8d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column("event_object_position", "pos_x", nullable=True)
    op.alter_column("event_object_position", "pos_y", nullable=True)
    op.alter_column("event_object_position", "width", nullable=True)
    op.alter_column("event_object_position", "height", nullable=True)

    op.drop_constraint("chk_position_width_positive", "event_object_position", type_="check")
    op.drop_constraint("chk_position_height_positive", "event_object_position", type_="check")
    op.create_check_constraint(
        "chk_position_width_positive", "event_object_position", "width IS NULL OR width > 0"
    )
    op.create_check_constraint(
        "chk_position_height_positive", "event_object_position", "height IS NULL OR height > 0"
    )

    op.execute(
        "COMMENT ON COLUMN event_object_position.pos_x IS "
        "'일반 카메라 기반 감지(EQUIPMENT 이외 object_type_code)는 항상 값이 있어야 "
        "한다. 열화상(EQUIPMENT)은 추적된 바운딩박스가 없어 NULL(DB 제약이 아니라 "
        "애플리케이션 코드(app.services.event.position)에서 강제한다)'"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("chk_position_width_positive", "event_object_position", type_="check")
    op.drop_constraint("chk_position_height_positive", "event_object_position", type_="check")
    op.create_check_constraint(
        "chk_position_width_positive", "event_object_position", "width > 0"
    )
    op.create_check_constraint(
        "chk_position_height_positive", "event_object_position", "height > 0"
    )

    op.alter_column("event_object_position", "pos_x", nullable=False)
    op.alter_column("event_object_position", "pos_y", nullable=False)
    op.alter_column("event_object_position", "width", nullable=False)
    op.alter_column("event_object_position", "height", nullable=False)
