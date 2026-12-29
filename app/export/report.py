"""Экспорт отчётов: JSON / CSV / XLSX."""
from __future__ import annotations

import csv
import io
import json
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

REPORT_HEADERS = [
    "№", "ФИО", "2", "3", "4", "5",
    "Обычных", "Средняя обычных", "Итоговых", "Средняя итоговых", "Зачёт", "Итог", "Статус",
]
REPORT_KEYS = [
    "number", "full_name", "cnt2", "cnt3", "cnt4", "cnt5",
    "n_regular", "avg_regular", "n_final", "avg_final", "avg_credit", "final_score", "status_label",
]


def _cell_value(row: dict[str, Any], key: str) -> Any:
    v = row.get(key)
    if key == "status_label" and not v:
        return row.get("status", "")
    if isinstance(v, float):
        return round(v, 2)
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


def report_to_xlsx(report: dict[str, Any], grid: dict[str, Any] | None = None) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Итоги"

    for c, h in enumerate(REPORT_HEADERS, start=1):
        ws.cell(row=1, column=c, value=h)

    for r, row in enumerate(report.get("rows", []), start=2):
        for c, key in enumerate(REPORT_KEYS, start=1):
            ws.cell(row=r, column=c, value=_cell_value(row, key))

    _style_sheet(ws, REPORT_HEADERS, [5, 38, 6, 6, 6, 6, 9, 16, 9, 16, 10, 8, 16], final_cols={12})

    # Второй лист — сырые ячейки для проверки (если передан grid).
    if grid:
        ws2 = wb.create_sheet("Сырые ячейки")
        cols = grid.get("columns", [])
        headers = ["№", "ФИО"] + [
            (c.get("header_raw") or f"Колонка {i + 1}")
            + (" (итог.)" if c.get("kind") == "final" or c.get("is_final") else "")
            + (" (зачёт)" if c.get("kind") == "credit" else "")
            for i, c in enumerate(cols)
        ] + ["Итог"]
        for c, h in enumerate(headers, start=1):
            ws2.cell(row=1, column=c, value=h)
        for r, st in enumerate(grid.get("students", []), start=2):
            ws2.cell(row=r, column=1, value=st.get("number"))
            ws2.cell(row=r, column=2, value=st.get("full_name"))
            for i, cell in enumerate(st.get("cells", [])):
                ws2.cell(row=r, column=3 + i, value=cell.get("raw_text") or "")
            res = st.get("result") or {}
            ws2.cell(row=r, column=3 + len(cols), value=res.get("final_score"))
        _style_sheet(ws2, headers, [5, 34] + [11] * len(cols) + [8])

    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()
