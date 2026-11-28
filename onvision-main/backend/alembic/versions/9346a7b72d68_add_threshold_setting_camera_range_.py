"""add threshold_setting camera measurable range check (-20~150)

Revision ID: 9346a7b72d68
Revises: c37c0ad1cd26
Create Date: 2026-08-08 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9346a7b72d68"
down_revision: str | Sequence[str] | None = "c37c0ad1cd26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 카메라(열화상)가 측정 가능한 온도 범위(℃).
_MIN_TEMPERATURE = "-20"
_MAX_TEMPERATURE = "150"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_check_constraint(
        "chk_threshold_setting_min_within_camera_range",
        "threshold_setting",
        f"min_threshold_value IS NULL OR "
        f"(min_threshold_value >= {_MIN_TEMPERATURE} AND min_threshold_value <= {_MAX_TEMPERATURE})",
    )
    op.create_check_constraint(
        "chk_threshold_setting_max_within_camera_range",
        "threshold_setting",
        f"max_threshold_value IS NULL OR "
        f"(max_threshold_value >= {_MIN_TEMPERATURE} AND max_threshold_value <= {_MAX_TEMPERATURE})",
    )
    op.execute(
        "COMMENT ON CONSTRAINT chk_threshold_setting_min_within_camera_range "
        "ON threshold_setting IS "
        "'카메라(열화상) 측정 가능 범위(-20~150℃)로 하한 임계값을 제한'"
    )
    op.execute(
        "COMMENT ON CONSTRAINT chk_threshold_setting_max_within_camera_range "
        "ON threshold_setting IS "
        "'카메라(열화상) 측정 가능 범위(-20~150℃)로 상한 임계값을 제한'"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "chk_threshold_setting_max_within_camera_range", "threshold_setting", type_="check"
    )
    op.drop_constraint(
        "chk_threshold_setting_min_within_camera_range", "threshold_setting", type_="check"
    )
