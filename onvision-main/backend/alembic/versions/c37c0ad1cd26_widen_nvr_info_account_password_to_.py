"""widen nvr_info account_password to varchar(500)

Revision ID: c37c0ad1cd26
Revises: 092557d05123
Create Date: 2026-08-06 17:42:19.332376

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c37c0ad1cd26"
down_revision: str | Sequence[str] | None = "092557d05123"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column(
        "nvr_info",
        "account_password",
        existing_type=sa.VARCHAR(length=255),
        type_=sa.VARCHAR(length=500),
        existing_nullable=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.alter_column(
        "nvr_info",
        "account_password",
        existing_type=sa.VARCHAR(length=500),
        type_=sa.VARCHAR(length=255),
        existing_nullable=False,
    )
