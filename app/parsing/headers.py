"""Разбор шапки журнала: дата, тема, признак итоговой колонки."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

FINAL_KEYWORDS = (
    "итог",
    "итого",
    "за семестр",
    "семестр",
    "concluding",
    "final",
    "зачёт",
    "зачет",
    "экзамен",
)

_DATE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*[./\-]\s*(\d{1,2})(?:\s*[./\-]\s*(\d{2,4}))?(?!\d)"
)
_MONTH_NAMES = {
    "янв": 1, "фев": 2, "мар": 3, "апр": 4, "мая": 5, "май": 5, "июн": 6,
    "июл": 7, "авг": 8, "сен": 9, "окт": 10, "ноя": 11, "дек": 12,
}
_MONTH_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*(янв|фев|мар|апр|ма[йя]|июн|июл|авг|сен|окт|ноя|дек)\w*",
    re.IGNORECASE,
)


def parse_date(raw: str | None, default_year: int | None = None) -> date | None:
    """Вытащить дату из шапки колонки.

    Поддерживает ``09/02``, ``9.02``, ``09/02/26``, ``09/02/2026``, ``9 фев``.
    День/месяц могут идти в формате ДД/ММ (журналы) — если первое число > 31,
    пробуем ММ/ДД. Год берётся из строки, иначе ``default_year`` (или 2000 —
    чтобы дата была валидной; для отчёта важен день/месяц).
    """
    if not raw:
        return None
    s = str(raw).strip()

    m = _MONTH_RE.search(s)
    if m:
        day, mon_tok = int(m.group(1)), m.group(2).lower()
        month = _MONTH_NAMES.get(mon_tok[:3]) or _MONTH_NAMES.get(mon_tok[:4])
        year = default_year or 2000
        try:
            return date(year, month, day)
        except (TypeError, ValueError):
            return None

    m = _DATE_RE.search(s)
    if not m:
        return None
    a, b, y = int(m.group(1)), int(m.group(2)), m.group(3)
    year = default_year or 2000
    if y:
        year = int(y)
        if year < 100:
            year += 2000
    day, month = a, b
    if not (1 <= month <= 12 and 1 <= day <= 31):
        day, month = b, a
    try:
        return date(year, month, day)
    except ValueError:
        return None


def is_final_header(raw: str | None, is_red: bool = False) -> bool:
    """Итоговая колонка — по красному цвету и/или ключевому слову в шапке."""
    if is_red:
        return True
    low = (raw or "").lower()
    return any(k in low for k in FINAL_KEYWORDS)


@dataclass(frozen=True)
class ColumnInfo:
    date: date | None
    topic: str
    is_final: bool
    kind: str  # "final" | "lesson"


def classify_column(
    header_raw: str | None,
    *,
    is_red: bool = False,
    default_year: int | None = None,
    topic_raw: str | None = None,
) -> ColumnInfo:
    """Классифицировать колонку журнала по шапке и цвету."""
    raw = header_raw or ""
    topic = (topic_raw if topic_raw is not None else raw).strip()
    d = parse_date(raw, default_year=default_year)
    final = is_final_header(raw, is_red=is_red) or is_final_header(topic, is_red=is_red)
    if d is not None:
        # Тему не дублируем датой, если отдельной темы нет.
        topic = re.sub(r"\s+", " ", topic).strip()
    return ColumnInfo(date=d, topic=topic, is_final=final, kind="final" if final else "lesson")


def parse_student_header(raw: str | None) -> tuple[int | None, str]:
    """``"3. Валуев Андрей"`` -> ``(3, "Валуев Андрей")``."""
    s = re.sub(r"\s+", " ", (raw or "").strip())
    m = re.match(r"^(\d{1,3})\s*[.)]?\s*(.*)$", s)
    if m and (m.group(2) or "." in s):
        return int(m.group(1)), m.group(2).strip()
    return None, s


def clean_full_name(raw: str | None) -> str:
    """ФИО для отображения: без номера, лишних пробелов; регистр сохраняем."""
    _, name = parse_student_header(raw)
    return re.sub(r"\s+", " ", name).strip()
