"""column kind credit + student_results credit fields

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-26 10:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0002'
down_revision: Union[str, None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # SQLite не умеет менять CHECK на месте — batch-режим пересоздаёт таблицу.
    with op.batch_alter_table('journal_columns', recreate='always') as batch_op:
        batch_op.drop_constraint('ck_journal_columns_kind', type_='check')
        batch_op.create_check_constraint(
            'ck_journal_columns_kind', "kind IN ('lesson','final','credit')"
        )
    op.add_column(
        'student_results',
        sa.Column('n_credit', sa.Integer(), nullable=False, server_default='0'),
    )
    op.add_column(
        'student_results',
        sa.Column('avg_credit', sa.Numeric(precision=5, scale=2), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('student_results', 'avg_credit')
    op.drop_column('student_results', 'n_credit')
    with op.batch_alter_table('journal_columns', recreate='always') as batch_op:
        batch_op.drop_constraint('ck_journal_columns_kind', type_='check')
        batch_op.create_check_constraint(
            'ck_journal_columns_kind', "kind IN ('lesson','final')"
        )
