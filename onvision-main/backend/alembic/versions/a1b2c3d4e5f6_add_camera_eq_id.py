"""add camera eq_id (마크로버 설비번호)

마크로버 이벤트 API의 `EQ_ID`(설비번호)로 보낼 고정 식별자를 카메라 마스터에
추가한다. 그동안은 `camera_id`(자동 증가 PK)를 그대로 EQ_ID로 보냈는데, 이 값은
DB를 다시 만들거나 카메라를 삭제·재등록하면 바뀌어 버려서 마크로버 쪽에서 같은
설비를 계속 같은 것으로 인식할 수 없었다.

설비번호는 마크로버가 부여한 값을 그대로 쓴다 - 일반 카메라는 CCNO-001부터,
열화상 카메라는 CCTM-001부터. camera_id처럼 자동 부여되는 값이 아니므로 카메라
등록 시 사람이 직접 입력한다(NOT NULL - 값 없이는 등록할 수 없다).

Revision ID: a1b2c3d4e5f6
Revises: c1a9d4e7f2b0
Create Date: 2026-09-04 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f6"
down_revision: str | Sequence[str] | None = "c1a9d4e7f2b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "camera",
        sa.Column(
            "eq_id",
            sa.String(length=20),
            nullable=False,
            comment=(
                "마크로버 이벤트 API의 EQ_ID(설비번호)로 전송할 고정 식별자"
                "(예: CCNO-001 일반, CCTM-001 열화상). camera_id와 달리 DB를 다시 "
                "만들어도 바뀌지 않아야 하므로 사람이 직접 입력한다"
            ),
        ),
    )
    op.create_unique_constraint("uq_camera_eq_id", "camera", ["eq_id"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("uq_camera_eq_id", "camera", type_="unique")
    op.drop_column("camera", "eq_id")
