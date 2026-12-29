"""Поиск сетки таблицы и нарезка ячеек.

Стратегия
---------
1. Красные линии/текст (HSV-маска) -> полосы красных колонок («Итоговая»).
2. Вертикальные границы: Hough-отрезки, сгруппированные по X; при неудаче —
   равномерная сетка (``method="fallback_uniform"``).
3. Горизонтальные границы: Hough-отрезки, сгруппированные по Y.
4. Валидация координат: монотонность, минимальный размер ячейки, границы кадра.
   При провале валидации — откат на равномерную сетку с пониженной уверенностью.

Layout можно построить и из bbox, которые вернула VLM (``Layout.from_cells``) —
тогда OpenCV-сетка не нужна.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator, Sequence

import cv2
import numpy as np

from app.imaging.preprocess import PreprocessResult, preprocess_image


# --------------------------------------------------------------------------- #
# Красные колонки
# --------------------------------------------------------------------------- #

def red_mask(img_bgr: np.ndarray) -> np.ndarray:
    """Бинарная маска красных чернил (0/255)."""
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    mask = (((h <= 12) | (h >= 165)) & (s >= 40) & (v >= 55)).astype(np.uint8) * 255
    # Убрать мелкий шум.
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return mask


def detect_red_bands(
    img_bgr: np.ndarray,
    *,
    min_frac: float = 0.06,
    min_width: int = 12,
    gap: int = 8,
) -> list[tuple[int, int]]:
    """Найти x-полосы красных колонок (каждая — кандидат в «Итоговая»).

    Полоса = диапазон x, где доля красных пикселей по высоте заметна.
    Возвращает список ``(x0, x1)`` слева направо.
    """
    mask = red_mask(img_bgr)
    h, w = mask.shape
    if h == 0 or w == 0:
        return []
    proj = (mask > 0).mean(axis=0)
    idx = np.where(proj >= min_frac)[0]
    if len(idx) == 0:
        return []
    bands: list[list[int]] = []
    start = prev = int(idx[0])
    for x in idx[1:]:
        x = int(x)
        if x - prev <= gap:
            prev = x
        else:
            bands.append([start, prev])
            start = prev = x
    bands.append([start, prev])

    out: list[tuple[int, int]] = []
    for x0, x1 in bands:
        # Расширяем полосу до фактических границ красных линий.
        seg = proj[max(0, x0 - 4): min(w, x1 + 5)]
        if x1 - x0 + 1 < min_width:
            continue
        out.append((x0, x1))
    return out


# --------------------------------------------------------------------------- #
# Линии
# --------------------------------------------------------------------------- #

def _cluster_positions(values: Sequence[float], tol: float) -> list[float]:
    """Сгруппировать близкие координаты, вернуть средние."""
    if not values:
        return []
    vals = sorted(float(v) for v in values)
    clusters: list[list[float]] = [[vals[0]]]
    for v in vals[1:]:
        if v - clusters[-1][-1] <= tol:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    return [float(np.mean(c)) for c in clusters]


def _dedupe_sorted(xs: Iterable[float], min_gap: float) -> list[int]:
    out: list[int] = []
    for x in sorted(xs):
        xi = int(round(x))
        if out and xi - out[-1] < min_gap:
            out[-1] = (out[-1] + xi) // 2
        else:
            out.append(xi)
    return out


def _hough_segments(gray: np.ndarray, *, min_len_frac: float) -> np.ndarray:
    h, w = gray.shape
    edges = cv2.Canny(gray, 40, 120, apertureSize=3)
    min_len = int(min(h, w) * min_len_frac)
    lines = cv2.HoughLinesP(
        edges, 1, np.pi / 360, threshold=60, minLineLength=max(30, min_len), maxLineGap=20
    )
    if lines is None:
        return np.zeros((0, 4), dtype=np.float32)
    return np.asarray(lines).reshape(-1, 4).astype(np.float32)


def detect_vertical_candidates(
    gray: np.ndarray,
    *,
    min_len_frac: float = 0.22,
    angle_tol_deg: float = 8.0,
) -> list[tuple[float, float]]:
    """Вертикальные отрезки: ``[(x_mid, length), ...]``."""
    h, w = gray.shape
    segs = _hough_segments(gray, min_len_frac=min_len_frac)
    out: list[tuple[float, float]] = []
    for x1, y1, x2, y2 in segs:
        dx, dy = x2 - x1, y2 - y1
        length = float(np.hypot(dx, dy))
        if length < h * min_len_frac:
            continue
        ang = abs(float(np.degrees(np.arctan2(dx, dy))))  # 0 = строго вертикально
        if ang > 90.0:
            ang = 180.0 - ang
        if ang <= angle_tol_deg:
            out.append(((x1 + x2) / 2.0, length))
    return out


def detect_horizontal_candidates(
    gray: np.ndarray,
    *,
    min_len_frac: float = 0.30,
    angle_tol_deg: float = 8.0,
) -> list[tuple[float, float]]:
    """Горизонтальные отрезки: ``[(y_mid, length), ...]``."""
    h, w = gray.shape
    segs = _hough_segments(gray, min_len_frac=min_len_frac)
    out: list[tuple[float, float]] = []
    for x1, y1, x2, y2 in segs:
        dx, dy = x2 - x1, y2 - y1
        length = float(np.hypot(dx, dy))
        if length < w * min_len_frac:
            continue
        ang = abs(float(np.degrees(np.arctan2(dy, dx))))
        if ang > 90.0:
            ang = 180.0 - ang
        if ang <= angle_tol_deg:
            out.append(((y1 + y2) / 2.0, length))
    return out


def detect_column_boundaries(
    gray: np.ndarray,
    red_bands: Sequence[tuple[int, int]] = (),
    *,
    min_len_frac: float = 0.28,
    min_gap: int = 14,
) -> list[int]:
    """Кандидаты вертикальных границ колонок (включая края красных полос)."""
    h, w = gray.shape
    cands = detect_vertical_candidates(gray, min_len_frac=min_len_frac)
    # Вес линии: длина отрезка; берём только достаточно длинные.
    strong = [x for x, length in cands if length >= h * max(min_len_frac, 0.30)]
    xs = _cluster_positions(strong, tol=10)
    xs = _dedupe_sorted(xs, min_gap)

    # Границы красных колонок добавляем принудительно (по маске они точнее).
    extra: list[int] = []
    for x0, x1 in red_bands:
        extra.extend([x0, x1])
    xs = _dedupe_sorted(xs + extra, min_gap)
    return xs


def detect_row_boundaries(
    gray: np.ndarray,
    *,
    min_len_frac: float = 0.35,
    min_gap: int = 12,
) -> list[int]:
    """Кандидаты горизонтальных границ строк."""
    h, w = gray.shape
    cands = detect_horizontal_candidates(gray, min_len_frac=min_len_frac)
    strong = [y for y, length in cands if length >= w * max(min_len_frac, 0.40)]
    ys = _cluster_positions(strong, tol=8)
    return _dedupe_sorted(ys, min_gap)


# --------------------------------------------------------------------------- #
# Layout
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class CellBox:
    row_idx: int
    col_idx: int
    x: int
    y: int
    w: int
    h: int

    @property
    def x2(self) -> int:
        return self.x + self.w

    @property
    def y2(self) -> int:
        return self.y + self.h

    @property
    def bbox(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.w, self.h

    def as_dict(self) -> dict:
        return {"row_idx": self.row_idx, "col_idx": self.col_idx, "x": self.x, "y": self.y, "w": self.w, "h": self.h}


@dataclass
class Layout:
    width: int
    height: int
    xs: list[int]
    ys: list[int]
    column_red: list[bool] = field(default_factory=list)
    method: str = "hough"
    deskew_angle: float = 0.0
    perspective_applied: bool = False
    confidence: float = 0.0

    @property
    def n_cols(self) -> int:
        return max(0, len(self.xs) - 1)

    @property
    def n_rows(self) -> int:
        return max(0, len(self.ys) - 1)

    def cell(self, row_idx: int, col_idx: int) -> CellBox:
        x0, x1 = self.xs[col_idx], self.xs[col_idx + 1]
        y0, y1 = self.ys[row_idx], self.ys[row_idx + 1]
        return CellBox(row_idx, col_idx, int(x0), int(y0), int(x1 - x0), int(y1 - y0))

    def cells(self) -> list[CellBox]:
        return [self.cell(r, c) for r in range(self.n_rows) for c in range(self.n_cols)]

    def column_is_final(self, col_idx: int) -> bool:
        if 0 <= col_idx < len(self.column_red):
            return bool(self.column_red[col_idx])
        return False

    def validate(self, min_cell_w: int = 12, min_cell_h: int = 10) -> tuple[bool, list[str]]:
        errors: list[str] = []
        if self.n_cols < 2 or self.n_rows < 2:
            errors.append("too_few_lines")
        if any(b <= a for a, b in zip(self.xs, self.xs[1:])):
            errors.append("xs_not_increasing")
        if any(b <= a for a, b in zip(self.ys, self.ys[1:])):
            errors.append("ys_not_increasing")
        if self.xs and (self.xs[0] < -5 or self.xs[-1] > self.width + 5):
            errors.append("xs_out_of_bounds")
        if self.ys and (self.ys[0] < -5 or self.ys[-1] > self.height + 5):
            errors.append("ys_out_of_bounds")
        widths = [b - a for a, b in zip(self.xs, self.xs[1:])]
        heights = [b - a for a, b in zip(self.ys, self.ys[1:])]
        if widths and min(widths) < min_cell_w:
            errors.append("cell_too_narrow")
        if heights and min(heights) < min_cell_h:
            errors.append("cell_too_short")
        return (not errors), errors

    def to_dict(self) -> dict:
        return {
            "width": self.width,
            "height": self.height,
            "xs": list(self.xs),
            "ys": list(self.ys),
            "n_cols": self.n_cols,
            "n_rows": self.n_rows,
            "column_red": list(self.column_red),
            "method": self.method,
            "deskew_angle": self.deskew_angle,
            "perspective_applied": self.perspective_applied,
            "confidence": self.confidence,
        }

    @classmethod
    def from_cells(
        cls,
        width: int,
        height: int,
        boxes: Iterable[tuple[int, int, int, int, int, int]],
        *,
        column_red: Sequence[bool] | None = None,
        method: str = "ocr_boxes",
        confidence: float = 0.8,
    ) -> "Layout":
        """Построить сетку из bbox ячеек, которые вернула VLM.

        ``boxes`` — ``(row_idx, col_idx, x, y, w, h)``. Границы колонок/строк
        восстанавливаются как объединение bbox по каждому индексу.
        """
        boxes = list(boxes)
        if not boxes:
            return cls(width=width, height=height, xs=[], ys=[], method=method, confidence=0.0)
        n_cols = max(b[1] for b in boxes) + 1
        n_rows = max(b[0] for b in boxes) + 1
        xs: list[int | None] = [None] * (n_cols + 1)
        ys: list[int | None] = [None] * (n_rows + 1)

        def put(arr: list[int | None], i: int, v: int) -> None:
            cur = arr[i]
            arr[i] = v if cur is None else (min(cur, v) if i == 0 else max(cur, v))

        for r, c, x, y, w, h in boxes:
            x, y = max(0, int(x)), max(0, int(y))
            x2, y2 = min(width, x + int(w)), min(height, y + int(h))
            if xs[c] is None:
                xs[c] = x
            else:
                xs[c] = min(xs[c], x)
            if xs[c + 1] is None:
                xs[c + 1] = x2
            else:
                xs[c + 1] = max(xs[c + 1], x2)
            if ys[r] is None:
                ys[r] = y
            else:
                ys[r] = min(ys[r], y)
            if ys[r + 1] is None:
                ys[r + 1] = y2
            else:
                ys[r + 1] = max(ys[r + 1], y2)

        # Заполняем пропуски линейной интерполяцией/соседями.
        xs_f = _fill_missing(xs, width)
        ys_f = _fill_missing(ys, height)
        red = list(column_red) if column_red is not None else [False] * n_cols
        return cls(
            width=width, height=height, xs=xs_f, ys=ys_f, column_red=red[:n_cols],
            method=method, confidence=confidence,
        )


def _fill_missing(arr: list[int | None], limit: int) -> list[int]:
    n = len(arr)
    out = [0 if v is None else int(v) for v in arr]
    i = 0
    while i < n:
        if arr[i] is None:
            j = i
            while j < n and arr[j] is None:
                j += 1
            left = out[i - 1] if i > 0 else 0
            right = int(arr[j]) if j < n and arr[j] is not None else limit
            steps = j - i + 1
            for k in range(i, j):
                out[k] = int(round(left + (right - left) * (k - i + 1) / steps))
            i = j
        else:
            i += 1
    return out


def uniform_layout(
    width: int,
    height: int,
    n_cols: int,
    n_rows: int,
    *,
    x0: int = 0,
    y0: int = 0,
    x1: int | None = None,
    y1: int | None = None,
    column_red: Sequence[bool] | None = None,
    method: str = "fallback_uniform",
    confidence: float = 0.2,
) -> Layout:
    """Равномерная сетка — запасной вариант, когда линии не найдены."""
    x1 = width if x1 is None else x1
    y1 = height if y1 is None else y1
    n_cols = max(1, n_cols)
    n_rows = max(1, n_rows)
    xs = [int(round(x0 + (x1 - x0) * i / n_cols)) for i in range(n_cols + 1)]
    ys = [int(round(y0 + (y1 - y0) * i / n_rows)) for i in range(n_rows + 1)]
    red = list(column_red) if column_red is not None else [False] * n_cols
    return Layout(
        width=width, height=height, xs=xs, ys=ys, column_red=red[:n_cols],
        method=method, confidence=confidence,
    )


def detect_layout(
    prep: PreprocessResult,
    *,
    fallback_cols: int = 16,
    fallback_rows: int = 20,
    table_y0_frac: float = 0.0,
    table_y1_frac: float = 1.0,
) -> Layout:
    """Найти сетку таблицы на предобработанном изображении."""
    img = prep.image
    gray = prep.gray
    h, w = gray.shape[:2]

    red_bands = detect_red_bands(img)
    xs = detect_column_boundaries(gray, red_bands)
    ys = detect_row_boundaries(gray)

    # Оставляем область таблицы (иногда в кадр попадают поля/фон).
    if xs:
        xs = [x for x in xs if 0 <= x <= w]
    if ys:
        ys = [y for y in ys if 0 <= y <= h]

    red_cols: list[bool] = []
    if len(xs) >= 2:
        for i in range(len(xs) - 1):
            cx0, cx1 = xs[i], xs[i + 1]
            red_cols.append(any(not (cx1 <= b0 or cx0 >= b1) for b0, b1 in red_bands))

    layout = Layout(
        width=w, height=h, xs=xs, ys=ys, column_red=red_cols,
        method="hough", deskew_angle=prep.deskew_angle, perspective_applied=prep.perspective_applied,
        confidence=0.6,
    )
    ok, _errors = layout.validate()
    # Слишком много/мало линий — почти наверняка шум (например, линии тетрадной сетки).
    if ok and not (3 <= layout.n_cols <= 40 and 3 <= layout.n_rows <= 80):
        ok = False
    # Регулярность: реальные колонки/строки журнала сопоставимы по ширине.
    # Если линии «рваные» (тетрадная сетка, обрывки), доверять им нельзя.
    if ok and not (_is_regular(layout.xs, layout.width) and _is_regular(layout.ys, layout.height)):
        ok = False
    if not ok:
        fb = uniform_layout(
            w, h, fallback_cols, fallback_rows,
            y0=int(h * table_y0_frac), y1=int(h * table_y1_frac),
            method="fallback_uniform", confidence=0.2,
        )
        fb.deskew_angle = prep.deskew_angle
        fb.perspective_applied = prep.perspective_applied
        # Красные полосы переносим на равномерную сетку: колонка считается
        # итоговой, если хотя бы на 30% полосы перекрывается с ней.
        def _overlaps_red(i: int) -> bool:
            cx0, cx1 = fb.xs[i], fb.xs[i + 1]
            for b0, b1 in red_bands:
                overlap = min(cx1, b1) - max(cx0, b0)
                if overlap > 0 and overlap >= 0.3 * (b1 - b0):
                    return True
            return False

        fb.column_red = [_overlaps_red(i) for i in range(fb.n_cols)]
        return fb

    layout.confidence = 0.6 if len(red_bands) else 0.45
    return layout


def _is_regular(lines: Sequence[int], span: int, max_dev: float = 0.45) -> bool:
    """Проверка «похожести на таблицу»: ширины сопоставимы и не мелкие.

    Линии тетрадной сетки дают шаг ~20-30 px при ширине кадра ~1500 px — это
    заведомо не колонки журнала, поэтому медианный шаг должен быть не меньше
    3.5% ширины/высоты кадра, а 90% шагов — в пределах ±45% от медианы.
    """
    if len(lines) < 3 or span <= 0:
        return False
    widths = sorted(b - a for a, b in zip(lines, lines[1:]))
    med = float(np.median(widths))
    if med < span * 0.035:
        return False
    deviating = sum(1 for x in widths if abs(x - med) / med > max_dev)
    return deviating <= len(widths) * 0.10


# --------------------------------------------------------------------------- #
# Нарезка ячеек
# --------------------------------------------------------------------------- #

def crop_cell(img: np.ndarray, box: CellBox, *, pad: int = 2) -> np.ndarray:
    h, w = img.shape[:2]
    x0 = max(0, box.x + pad)
    y0 = max(0, box.y + pad)
    x1 = min(w, box.x2 - pad)
    y1 = min(h, box.y2 - pad)
    if x1 <= x0 or y1 <= y0:
        return img[0:0, 0:0]
    return img[y0:y1, x0:x1].copy()


def iter_cell_images(img: np.ndarray, layout: Layout) -> Iterator[tuple[CellBox, np.ndarray]]:
    for box in layout.cells():
        yield box, crop_cell(img, box)


def save_cell_crops(
    img: np.ndarray,
    layout: Layout,
    out_dir: str | Path,
    *,
    prefix: str = "cell",
    pad: int = 2,
) -> dict[tuple[int, int], str]:
    """Сохранить кропы ячеек в ``out_dir``; вернуть ``{(row, col): path}``."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    saved: dict[tuple[int, int], str] = {}
    for box in layout.cells():
        crop = crop_cell(img, box, pad=pad)
        if crop.size == 0:
            continue
        p = out / f"{prefix}_r{box.row_idx:03d}_c{box.col_idx:03d}.png"
        cv2.imwrite(str(p), crop)
        saved[(box.row_idx, box.col_idx)] = str(p)
    return saved


def draw_layout(img: np.ndarray, layout: Layout) -> np.ndarray:
    """Отладочная визуализация: зелёные линии сетки, красные — итоговые колонки."""
    dbg = img.copy()
    for x in layout.xs:
        cv2.line(dbg, (int(x), 0), (int(x), layout.height), (0, 180, 0), 1)
    for y in layout.ys:
        cv2.line(dbg, (0, int(y)), (layout.width, int(y)), (0, 180, 0), 1)
    for c in range(layout.n_cols):
        if layout.column_is_final(c):
            cv2.rectangle(dbg, (layout.xs[c] + 1, 0), (layout.xs[c + 1] - 1, layout.height), (0, 0, 255), 2)
    return dbg


def analyze_image(path: str | Path, *, max_side: int = 1600, **layout_kwargs) -> tuple[PreprocessResult, Layout]:
    """Предобработка + поиск сетки одним вызовом."""
    prep = preprocess_image(path, max_side=max_side)
    layout = detect_layout(prep, **layout_kwargs)
    return prep, layout
