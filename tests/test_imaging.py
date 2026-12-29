"""Тесты предобработки и нарезки (раздел 2.2 плана)."""
from pathlib import Path

import cv2
import numpy as np
import pytest

from app.imaging import (
    Layout,
    analyze_image,
    crop_cell,
    detect_layout,
    detect_red_bands,
    draw_layout,
    iter_cell_images,
    preprocess_image,
    save_cell_crops,
    uniform_layout,
)
from app.imaging.preprocess import PreprocessResult

PHOTOS = Path(__file__).resolve().parent.parent / "photos"
PHOTO_1 = PHOTOS / "PXL_20261202_091659778.jpg"  # 345 лек
PHOTO_2 = PHOTOS / "PXL_20261226_042526368.jpg"  # 311 нед
_NEED_PHOTOS = not (PHOTO_1.exists() and PHOTO_2.exists())
_SKIP_PHOTOS_REASON = "исходные фото в photos/ не входят в репозиторий"


def _synthetic_table(cols: int = 6, rows: int = 10, cell: int = 100, margin: int = 40) -> np.ndarray:
    w = margin * 2 + cols * cell
    h = margin * 2 + rows * cell
    img = np.full((h, w, 3), 255, dtype=np.uint8)
    for i in range(cols + 1):
        x = margin + i * cell
        cv2.line(img, (x, margin), (x, h - margin), (40, 40, 40), 3)
    for j in range(rows + 1):
        y = margin + j * cell
        cv2.line(img, (margin, y), (w - margin, y), (40, 40, 40), 3)
    # Немного «рукописного» текста, чтобы сетка не была идеально пустой.
    for r in range(1, rows):
        for c in range(1, cols):
            cv2.putText(img, str(2 + (r + c) % 4), (margin + c * cell + 25, margin + r * cell + 65),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.4, (30, 30, 30), 3)
    return img


def test_synthetic_grid_detected_by_hough():
    img = _synthetic_table(cols=6, rows=10)
    prep = PreprocessResult(image=img, gray=cv2.cvtColor(img, cv2.COLOR_BGR2GRAY),
                            binary=cv2.threshold(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), 128, 255, cv2.THRESH_BINARY_INV)[1],
                            deskew_angle=0.0, perspective_applied=False)
    layout = detect_layout(prep, fallback_cols=6, fallback_rows=10)
    assert layout.method == "hough"
    assert layout.n_cols == 6
    assert layout.n_rows == 10
    ok, errors = layout.validate()
    assert ok, errors
    # Ячейки нарезаются и не пустые.
    cells = list(iter_cell_images(img, layout))
    assert len(cells) == 60
    box, crop = cells[0]
    assert crop.size > 0 and crop.shape[1] == box.w - 4


def test_layout_from_cells_roundtrip():
    boxes = [
        (0, 0, 10, 10, 50, 20), (0, 1, 60, 10, 50, 20),
        (1, 0, 10, 30, 50, 20), (1, 1, 60, 30, 50, 20),
    ]
    layout = Layout.from_cells(200, 100, boxes, column_red=[False, True])
    assert layout.xs == [10, 60, 110]
    assert layout.ys == [10, 30, 50]
    assert layout.column_is_final(1) and not layout.column_is_final(0)
    ok, errors = layout.validate()
    assert ok, errors


def test_uniform_layout_validation_failures():
    bad = Layout(width=100, height=100, xs=[10, 10, 50], ys=[0, 50, 100])
    ok, errors = bad.validate()
    assert not ok and "xs_not_increasing" in errors
    ok2, errors2 = uniform_layout(100, 100, 20, 2, method="fallback_uniform").validate()
    assert not ok2 and "cell_too_narrow" in errors2


def test_crop_cell_clamps_bounds():
    img = np.zeros((50, 50, 3), dtype=np.uint8)
    from app.imaging.grid import CellBox

    crop = crop_cell(img, CellBox(0, 0, -5, -5, 20, 20), pad=0)
    assert crop.shape[:2] == (15, 15)


@pytest.mark.parametrize(
    "photo",
    [
        pytest.param(PHOTO_1, id="345_lek", marks=pytest.mark.skipif(_NEED_PHOTOS, reason=_SKIP_PHOTOS_REASON)),
        pytest.param(PHOTO_2, id="311_ned", marks=pytest.mark.skipif(_NEED_PHOTOS, reason=_SKIP_PHOTOS_REASON)),
    ],
)
def test_preprocess_real_photos(photo):
    prep = preprocess_image(photo)
    h, w = prep.image.shape[:2]
    assert max(h, w) <= 1600
    assert max(h, w) >= 1400
    assert prep.perspective_applied is True
    assert abs(prep.deskew_angle) < 6.0
    ink_fraction = float((prep.binary > 0).mean())
    assert 0.02 < ink_fraction < 0.6


@pytest.mark.skipif(_NEED_PHOTOS, reason=_SKIP_PHOTOS_REASON)
def test_red_columns_detected_on_photo_311():
    prep = preprocess_image(PHOTO_2)
    bands = detect_red_bands(prep.image)
    # В журнале 311 нед две красные колонки «Итоговая» в правой части.
    assert len(bands) == 2, bands
    assert bands[0][0] < bands[1][0]
    assert all(b1 - b0 >= 20 for b0, b1 in bands)
    # Обе — правее середины таблицы.
    assert bands[0][0] > prep.image.shape[1] * 0.4


@pytest.mark.skipif(_NEED_PHOTOS, reason=_SKIP_PHOTOS_REASON)
def test_red_columns_detected_on_photo_345():
    prep = preprocess_image(PHOTO_1)
    bands = detect_red_bands(prep.image)
    assert len(bands) >= 2
    xs = [b[0] for b in bands]
    assert xs == sorted(xs)


@pytest.mark.parametrize(
    "photo",
    [
        pytest.param(PHOTO_1, id="345_lek", marks=pytest.mark.skipif(_NEED_PHOTOS, reason=_SKIP_PHOTOS_REASON)),
        pytest.param(PHOTO_2, id="311_ned", marks=pytest.mark.skipif(_NEED_PHOTOS, reason=_SKIP_PHOTOS_REASON)),
    ],
)
def test_layout_on_real_photos_is_valid(photo):
    prep, layout = analyze_image(photo)
    ok, errors = layout.validate()
    assert ok, errors
    assert layout.n_cols >= 4 and layout.n_rows >= 4
    assert any(layout.column_red), "должна быть найдена хотя бы одна итоговая колонка"
    assert layout.method in ("hough", "fallback_uniform")
    # Визуализация не падает.
    dbg = draw_layout(prep.image, layout)
    assert dbg.shape == prep.image.shape


def test_save_cell_crops(tmp_path):
    img = _synthetic_table(cols=3, rows=2, cell=80)
    layout = uniform_layout(img.shape[1], img.shape[0], 3, 2)
    saved = save_cell_crops(img, layout, tmp_path, prefix="t")
    assert len(saved) == 6
    assert all(Path(p).exists() for p in saved.values())
    assert len(list(tmp_path.glob("t_r*_c*.png"))) == 6


# --------------------------------------------------------------------------- #
# Подготовка фото для VLM (prepare_for_vlm / enhance_image)
# --------------------------------------------------------------------------- #

def test_prepare_for_vlm_none_only_resizes(tmp_path):
    from app.imaging.preprocess import prepare_for_vlm

    img = _synthetic_table(cols=3, rows=2, cell=80)  # 320x240
    p = tmp_path / "j.jpg"
    cv2.imwrite(str(p), img, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    prep = prepare_for_vlm(p, mode="none", max_side=1000)
    assert prep.mode == "none"
    assert (prep.width, prep.height) == (img.shape[1], img.shape[0])
    assert prep.deskew_angle == 0.0 and prep.perspective_applied is False
    # Без улучшения картинка совпадает с исходной (с точностью до JPEG).
    assert float(np.abs(prep.image.astype(int) - img.astype(int)).mean()) < 3.0


def test_prepare_for_vlm_enhance_improves_contrast_and_keeps_color(tmp_path):
    from app.imaging.preprocess import prepare_for_vlm

    h, w = 400, 600
    grad = np.tile(np.linspace(150, 210, w, dtype=np.uint8), (h, 1))
    img = cv2.cvtColor(grad, cv2.COLOR_GRAY2BGR)
    cv2.putText(img, "4+ 5 3", (40, 200), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (30, 30, 30), 4)
    cv2.line(img, (450, 40), (450, 360), (30, 30, 200), 4)  # красная линия (BGR)
    p = tmp_path / "j.jpg"
    cv2.imwrite(str(p), img, [int(cv2.IMWRITE_JPEG_QUALITY), 95])

    prep = prepare_for_vlm(p, mode="enhance")
    assert prep.mode == "enhance"
    assert prep.image.shape == img.shape
    # Контраст (std яркости) вырос после CLAHE.
    before = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).std()
    after = cv2.cvtColor(prep.image, cv2.COLOR_BGR2GRAY).std()
    assert after > before
    # Красная линия осталась красной (R заметно больше B).
    red_col = prep.image[:, 445:456].reshape(-1, 3).astype(int)
    assert red_col[:, 2].mean() > red_col[:, 0].mean() + 60


def test_prepare_for_vlm_deskews_tilted_image(tmp_path):
    from app.imaging.preprocess import estimate_skew, prepare_for_vlm

    img = np.full((600, 800, 3), 245, dtype=np.uint8)
    for y in range(100, 520, 60):
        cv2.line(img, (60, y), (740, y), (40, 40, 40), 3)
    M = cv2.getRotationMatrix2D((400, 300), 2.0, 1.0)
    tilted = cv2.warpAffine(img, M, (800, 600), borderValue=(245, 245, 245))
    p = tmp_path / "tilted.jpg"
    cv2.imwrite(str(p), tilted, [int(cv2.IMWRITE_JPEG_QUALITY), 95])

    prep = prepare_for_vlm(p, mode="enhance")
    assert 0.3 <= abs(prep.deskew_angle) < 4.0
    after = estimate_skew(cv2.cvtColor(prep.image, cv2.COLOR_BGR2GRAY))
    assert abs(after) < abs(prep.deskew_angle)


def test_prepare_for_vlm_invalid_mode_falls_back_to_enhance(tmp_path):
    from app.imaging.preprocess import prepare_for_vlm

    p = tmp_path / "j.jpg"
    cv2.imwrite(str(p), _synthetic_table(cols=2, rows=2, cell=60))
    prep = prepare_for_vlm(p, mode="что-то странное")
    assert prep.mode == "enhance"
