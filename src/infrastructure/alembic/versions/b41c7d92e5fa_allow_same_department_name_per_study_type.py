"""Allow the same department name and code once per study type

Creating a department with study type "Both" stores a Mainstream and a Credit row
with the same name and code. The unique indexes that include study_type stay.

Revision ID: b41c7d92e5fa
Revises: e0d429e0e693
Create Date: 2026-12-24 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b41c7d92e5fa"
down_revision: Union[str, Sequence[str], None] = "e0d429e0e693"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_index("idx_department_faculty_id_name", table_name="departments")
    op.drop_index("idx_department_faculty_id_code", table_name="departments")


def downgrade() -> None:
    """Downgrade schema. Fails if a faculty already has same-named departments."""
    op.create_index(
        "idx_department_faculty_id_code",
        "departments",
        ["faculty_id", sa.literal_column("lower(code)")],
        unique=True,
    )
    op.create_index(
        "idx_department_faculty_id_name",
        "departments",
        ["faculty_id", sa.literal_column("lower(name)")],
        unique=True,
    )
