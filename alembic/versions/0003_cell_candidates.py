"""journal_cells.candidates_json + journals.warnings_json

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-27 12:30:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0003'
down_revision: Union[str, None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('journal_cells', sa.Column('candidates_json', sa.Text(), nullable=True))
    op.add_column('journals', sa.Column('warnings_json', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('journals', 'warnings_json')
    op.drop_column('journal_cells', 'candidates_json')
