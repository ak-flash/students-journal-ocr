"""student_results — раздельные счётчики обычных/итоговых оценок, «нб» и расхождения

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-29 10:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0005'
down_revision: Union[str, None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NEW_COLUMNS = (
    'reg2', 'reg3', 'reg4', 'reg5', 'reg_nb',
    'fin2', 'fin3', 'fin4', 'fin5',
)


def upgrade() -> None:
    for name in _NEW_COLUMNS:
        op.add_column(
            'student_results',
            sa.Column(name, sa.Integer(), nullable=False, server_default='0'),
        )
    op.add_column('student_results', sa.Column('second_json', sa.Text(), nullable=True))

    # Бэкфилл: старые cnt2..cnt5 включали и обычные, и итоговые оценки,
    # поэтому переносим их в обычные — итоговые пользователь поправит вручную.
    conn = op.get_bind()
    conn.execute(sa.text(
        "UPDATE student_results SET reg2 = cnt2, reg3 = cnt3, reg4 = cnt4, reg5 = cnt5"
    ))


def downgrade() -> None:
    for name in reversed(_NEW_COLUMNS):
        op.drop_column('student_results', name)
    op.drop_column('student_results', 'second_json')
