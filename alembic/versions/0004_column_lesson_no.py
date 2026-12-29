"""journal_columns.lesson_no — номер занятия (две колонки на одно занятие)

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-28 10:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0004'
down_revision: Union[str, None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('journal_columns', sa.Column('lesson_no', sa.Integer(), nullable=True))

    # Бэкфилл существующих данных: до этой миграции одна колонка = одно занятие.
    conn = op.get_bind()
    rows = conn.execute(sa.text(
        "SELECT id, journal_id, kind FROM journal_columns ORDER BY journal_id, col_idx, id"
    )).fetchall()
    lesson_no_by_journal: dict[int, int] = {}
    for col_id, journal_id, kind in rows:
        if kind != 'lesson':
            continue
        lesson_no = lesson_no_by_journal.get(journal_id, 0)
        lesson_no_by_journal[journal_id] = lesson_no + 1
        conn.execute(
            sa.text("UPDATE journal_columns SET lesson_no = :no WHERE id = :id"),
            {"no": lesson_no, "id": col_id},
        )


def downgrade() -> None:
    op.drop_column('journal_columns', 'lesson_no')
