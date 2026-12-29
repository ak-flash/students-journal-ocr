"""Предобработка фото журнала: загрузка, перспектива, deskew, бинаризация."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


@dataclass
class PreprocessResult:
    image: np.ndarray          # итоговое цветное изображение (после перспективы и поворота)
    gray: np.ndarray
    binary: np.ndarray         # инвертированная бинаризация: линии/текст = 255, фон = 0
    deskew_angle: float        # на сколько градусов повёрнуто (против часовой, cv2 положительный = CCW)
    perspective_applied: bool


def load_image(path: str | Path) -> np.ndarray:
    """Загрузить изображение как BGR, учитывая EXIF-ориентацию."""
    from PIL import Image, ImageOps

    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        rgb = np.array(im)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def resize_max(img: np.ndarray, max_side: int = 1600) -> np.ndarray:
    h, w = img.shape[:2]
    m = max(h, w)
    if m <= max_side:
        return img
    scale = max_side / m
    return cv2.resize(img, (int(round(w * scale)), int(round(h * scale))), interpolation=cv2.INTER_AREA)


def order_points(pts: np.ndarray) -> np.ndarray:
    """Упорядочить 4 точки: tl, tr, br, bl."""
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    tl = pts[np.argmin(s)]
    br = pts[np.argmax(s)]
    tr = pts[np.argmin(d)]
    bl = pts[np.argmax(d)]
    return np.array([tl, tr, br, bl], dtype=np.float32)


def four_point_transform(img: np.ndarray, pts: np.ndarray) -> np.ndarray:
    tl, tr, br, bl = order_points(pts)
    wa = np.linalg.norm(br - bl)
    wb = np.linalg.norm(tr - tl)
    ha = np.linalg.norm(tr - br)
    hb = np.linalg.norm(tl - bl)
    W, H = int(max(wa, wb)), int(max(ha, hb))
    if W < 50 or H < 50:
        return img
    dst = np.array([[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]], dtype=np.float32)
    M = cv2.getPerspectiveTransform(np.array([tl, tr, br, bl], dtype=np.float32), dst)
    return cv2.warpPerspective(img, M, (W, H), flags=cv2.INTER_CUBIC)


def detect_document(img: np.ndarray) -> np.ndarray | None:
    """Найти 4 угла листа. Возвращает None, если лист не выделяется на фоне."""
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(gray, 40, 120)
    edges = cv2.dilate(edges, np.ones((5, 5), np.uint8), iterations=2)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    contours = sorted(contours, key=cv2.contourArea, reverse=True)[:5]
    img_area = float(h * w)
    for c in contours:
        area = cv2.contourArea(c)
        if area < 0.35 * img_area:
            continue
        peri = cv2.arcLength(c, True)
        for eps in (0.02, 0.03, 0.05, 0.08):
            approx = cv2.approxPolyDP(c, eps * peri, True)
            if len(approx) == 4 and cv2.isContourConvex(approx):
                return approx.reshape(4, 2).astype(np.float32)
    return None


def estimate_skew(gray: np.ndarray, max_angle: float = 12.0) -> float:
    """Оценить наклон по длинным почти горизонтальным линиям (Hough)."""
    h, w = gray.shape[:2]
    edges = cv2.Canny(gray, 50, 150, apertureSize=3)
    lines = cv2.HoughLinesP(
        edges, 1, np.pi / 360, threshold=max(60, w // 8),
        minLineLength=max(40, w // 6), maxLineGap=15,
    )
    if lines is None:
        return 0.0
    angles: list[float] = []
    for x1, y1, x2, y2 in np.asarray(lines).reshape(-1, 4):
        dx, dy = x2 - x1, y2 - y1
        if dx == 0:
            continue
        ang = float(np.degrees(np.arctan2(dy, dx)))
        # приводим к диапазону (-90, 90]
        if ang > 90:
            ang -= 180
        elif ang <= -90:
            ang += 180
        if abs(ang) <= max_angle:
            angles.append(ang)
    if len(angles) < 3:
        return 0.0
    return float(np.median(angles))


def rotate(img: np.ndarray, angle: float, border_value: tuple[int, int, int] = (255, 255, 255)) -> np.ndarray:
    h, w = img.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
    return cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=border_value)


def binarize(gray: np.ndarray) -> np.ndarray:
    """Адаптивная бинаризация (устойчива к неравномерному освещению и бликам).

    Возвращает инвертированное изображение: штрихи/линии = 255, фон = 0.
    """
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    g = clahe.apply(gray)
    g = cv2.GaussianBlur(g, (3, 3), 0)
    block = max(31, (min(gray.shape[:2]) // 40) | 1)
    binary = cv2.adaptiveThreshold(
        g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, block, 12
    )
    return binary


@dataclass
class PreparedImage:
    """Фото, подготовленное к отправке в VLM (исходные пропорции и цвет сохранены)."""

    image: np.ndarray
    mode: str = "enhance"
    width: int = 0
    height: int = 0
    deskew_angle: float = 0.0
    perspective_applied: bool = False
    scale: float = 1.0


def enhance_image(
    img: np.ndarray,
    *,
    clahe_clip: float = 2.0,
    sharpen: float = 0.6,
) -> np.ndarray:
    """Мягкое улучшение читаемости: CLAHE по яркости (цвет не трогаем) + лёгкая резкость.

    Цвет важен (красные чернила = итоговые колонки), поэтому работаем в LAB и
    меняем только канал L; в отличие от бинаризации, рукописные «4+», «нб» и
    красные пометки остаются различимыми.
    """
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=clahe_clip, tileGridSize=(8, 8))
    l_ch = clahe.apply(l_ch)
    out = cv2.cvtColor(cv2.merge([l_ch, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    if sharpen > 0:
        blur = cv2.GaussianBlur(out, (0, 0), 1.2)
        out = cv2.addWeighted(out, 1.0 + sharpen, blur, -sharpen, 0)
    return out


def prepare_for_vlm(
    path: str | Path,
    *,
    mode: str = "enhance",
    max_side: int = 1600,
    apply_deskew: bool = True,
    apply_perspective: bool = False,
    clahe_clip: float = 2.0,
    sharpen: float = 0.6,
) -> PreparedImage:
    """Подготовить фото журнала к отправке в VLM.

    ``mode``:
      * ``none``    — только EXIF-ориентация и уменьшение до ``max_side``;
      * ``enhance`` — плюс выравнивание наклона (deskew), CLAHE по яркости и
        лёгкая резкость. Перспективное выравнивание по умолчанию выключено:
        на фото разворота тетради автопоиск углов листа иногда режет таблицу.

    Возвращает ``PreparedImage``; ``image`` — BGR-массив для кодирования в JPEG.
    """
    mode = (mode or "enhance").strip().lower()
    if mode not in ("none", "enhance"):
        mode = "enhance"
    img = load_image(path)
    h0, w0 = img.shape[:2]
    img = resize_max(img, max_side)
    h, w = img.shape[:2]
    scale = (w / w0) if w0 else 1.0
    angle = 0.0
    perspective = False

    if mode == "enhance":
        if apply_perspective:
            corners = detect_document(img)
            if corners is not None:
                img = four_point_transform(img, corners)
                perspective = True
                h, w = img.shape[:2]
        if apply_deskew:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            angle = estimate_skew(gray)
            if abs(angle) >= 0.3:
                img = rotate(img, angle)
            else:
                angle = 0.0
        img = enhance_image(img, clahe_clip=clahe_clip, sharpen=sharpen)

    return PreparedImage(
        image=img,
        mode=mode,
        width=img.shape[1],
        height=img.shape[0],
        deskew_angle=round(angle, 3),
        perspective_applied=perspective,
        scale=round(scale, 4),
    )


def preprocess_image(
    path: str | Path,
    *,
    max_side: int = 1600,
    apply_perspective: bool = True,
    apply_deskew: bool = True,
) -> PreprocessResult:
    """Полный конвейер предобработки."""
    img = load_image(path)
    img = resize_max(img, max_side)

    perspective = False
    if apply_perspective:
        corners = detect_document(img)
        if corners is not None:
            img = four_point_transform(img, corners)
            perspective = True

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    angle = 0.0
    if apply_deskew:
        angle = estimate_skew(gray)
        if abs(angle) >= 0.15:
            img = rotate(img, angle)
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        else:
            angle = 0.0

    binary = binarize(gray)
    return PreprocessResult(
        image=img, gray=gray, binary=binary, deskew_angle=round(angle, 3), perspective_applied=perspective
    )
