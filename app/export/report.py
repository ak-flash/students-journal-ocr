"""Экспорт отчётов: JSON / CSV / XLSX (по счётчикам оценок)."""
from __future__ import annotations

import csv
import io
import json
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

COUNT_FIELDS = ("reg2", "reg3", "reg4", "reg5", "reg_nb", "fin2", "fin3", "fin4", "fin5")
COUNT_HEADERS = [
    "Обычных 2", "Обычных 3", "Обычных 4", "Обычных 5", "НБ",
    "Итоговых 2", "Итоговых 3", "Итоговых 4", "Итоговых 5",
]

REPORT_HEADERS = [
    "№", "ФИО", *COUNT_HEADERS,
    "Обычных", "Средняя обычных", "Итоговых", "Средняя итоговых", "Зачёт", "Итог", "Статус",
]
REPORT_KEYS = [
    "number", "full_name", *COUNT_FIELDS,
    "n_regular", "avg_regular", "n_final", "avg_final", "avg_credit", "final_score", "status_label",
]


FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _escape_formula(value: str) -> str:
    """Защита от formula injection в CSV/XLSX (ФИО и др. из OCR)."""
    if value and value[0] in FORMULA_PREFIXES:
        return "'" + value
    return value


def _cell_value(row: dict[str, Any], key: str) -> Any:
    v = row.get(key)
    if key == "status_label" and not v:
        v = row.get("status", "")
    if isinstance(v, float):
        return round(v, 2)
    if isinstance(v, str):
        return _escape_formula(v)
    return "" if v is None else v


def report_to_json(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2)


def report_to_csv(report: dict[str, Any], *, delimiter: str = ";") -> bytes:
    """CSV с UTF-8 BOM — корректно открывается в Excel (русская локаль)."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter, lineterminator="\r\n")
    w.writerow(REPORT_HEADERS)
    for row in report.get("rows", []):
        w.writerow([_cell_value(row, k) for k in REPORT_KEYS])
    return buf.getvalue().encode("utf-8-sig")


def _style_sheet(ws, headers: list[str], widths: list[int], *, final_cols: set[int] | None = None) -> None:
    thin = Side(style="thin", color="D0D5DD")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill("solid", fgColor="1F4E79")
    final_fill = PatternFill("solid", fgColor="FDE8E8")
    for c, (h, width) in enumerate(zip(headers, widths), start=1):
        cell = ws.cell(row=1, column=c, value=h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
        ws.column_dimensions[get_column_letter(c)].width = width
    ws.row_dimensions[1].height = 30
    ws.freeze_panes = "A2"
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(headers)):
        for cell in row:
            cell.border = border
            cell.alignment = Alignment(vertical="center")
            if final_cols and cell.column in final_cols:
                cell.fill = final_fill


def report_to_xlsx(report: dict[str, Any]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Итоги"

    for c, h in enumerate(REPORT_HEADERS, start=1):
        ws.cell(row=1, column=c, value=h)

    for r, row in enumerate(report.get("rows", []), start=2):
        for c, key in enumerate(REPORT_KEYS, start=1):
            ws.cell(row=r, column=c, value=_cell_value(row, key))

    _style_sheet(
        ws, REPORT_HEADERS,
        [5, 38, 9, 9, 9, 9, 7, 10, 10, 10, 10, 9, 16, 9, 16, 10, 8, 16],
        final_cols={17},
    )

    # Второй лист — количества по проверочной модели у студентов с расхождениями.
    discrepant = [
        row for row in report.get("rows", [])
        if row.get("second") and any(row.get("second", {}).get(k, 0) != row.get(k, 0) for k in COUNT_FIELDS)
    ]
    if discrepant:
        ws2 = wb.create_sheet("Расхождения")
        headers = ["№", "ФИО", *COUNT_HEADERS]
        for c, h in enumerate(headers, start=1):
            ws2.cell(row=1, column=c, value=h)
        for r, row in enumerate(discrepant, start=2):
            ws2.cell(row=r, column=1, value=row.get("number"))
            ws2.cell(row=r, column=2, value=_escape_formula(str(row.get("full_name") or "")))
            second = row.get("second") or {}
            for i, key in enumerate(COUNT_FIELDS):
                ws2.cell(row=r, column=3 + i, value=second.get(key, 0))
        _style_sheet(ws2, headers, [5, 38] + [10] * len(COUNT_FIELDS))

    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()
