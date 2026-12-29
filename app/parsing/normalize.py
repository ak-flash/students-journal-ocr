"""Нормализация сырого текста ячейки журнала в список целых оценок.

Правила (раздел 2.3 плана)
--------------------------
* ``"4+"``  -> ``[4]``            модификаторы ``+`` / ``-`` отбрасываются;
* ``"3+3"`` -> ``[3, 3]``         несколько оценок в одной ячейке;
* ``"4/4"`` -> ``[4, 4]``;
* ``"нб"``, ``"н/б"``, ``"не был"``, ``"К"``, ``"on"``/``"оп"``, ``"-"``, пусто -> ``[]``;
* цифры вне диапазона (0, 6..9; для итоговых ещё и 1) отбрасываются, ячейка
  помечается ``needs_review``;
* буквы/неизвестный текст -> ``[]`` + ``needs_review`` (пустая ячейка безопаснее
  выдуманной оценки).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# Причины результата.
REASON_OK = "ok"
REASON_EMPTY = "empty"
REASON_ABSENCE = "absence"
REASON_UNKNOWN_TEXT = "unknown_text"
REASON_INVALID_DIGIT = "invalid_digit"
REASON_AMBIGUOUS = "ambiguous"

REGULAR_MIN, REGULAR_MAX = 1, 5
FINAL_MIN, FINAL_MAX = 2, 5

_DASHES = dict.fromkeys(map(ord, "–—−‒―﹣－"), "-")
# Рукописная «З» вместо «3» — частая путаница; остальные буквы не трогаем,
# чтобы не ломать распознавание маркеров «on»/«оп»/«К».
_LOOKALIKE_DIGITS = str.maketrans({"З": "3", "з": "3"})

# Маркеры отсутствия/пропуска (после нормализации текста).
_ABSENCE_PATTERNS = [
    r"н\s*[/.\-]?\s*б",          # нб, н/б, н.б
    r"не\s*был[аио]?",           # не был(а)
    r"небыл[аио]?",
    r"отсутств\w*",
    r"нет",
    r"н\s*/\s*а",
    r"\bon\b",                    # латиница on
    r"\bоп\b",                    # кириллица оп
    r"\bк\b",                     # контрольная / пропуск
    r"\bk\b",
]
_ABSENCE_RE = re.compile("|".join(_ABSENCE_PATTERNS), re.IGNORECASE)

# Разрешённые разделители между оценками.
_SEPARATORS = set(" \t+-/\\,;.|")
# Символы-«пустышки» (прочерки, точки, крестики).
_EMPTY_CHARS = set("-–—−_.,;:/\\|·•*()[] \t\n\r")
# «Мусорные» символы, которые OCR часто добавляет вокруг цифр.
_NOISE_CHARS = set("'\"`^~=+<>")


@dataclass(frozen=True)
class ParsedCell:
    raw: str
    values: tuple[int, ...]
    is_final: bool = False
    confidence: float = 1.0
    needs_review: bool = False
    reason: str = REASON_OK
    rejected_digits: tuple[int, ...] = field(default_factory=tuple)

    @property
    def is_empty(self) -> bool:
        return not self.values

    def as_dict(self) -> dict:
        return {
            "raw": self.raw,
            "values": list(self.values),
            "is_final": self.is_final,
            "confidence": round(self.confidence, 3),
            "needs_review": self.needs_review,
            "reason": self.reason,
            "rejected_digits": list(self.rejected_digits),
        }


def preprocess(raw: str | None) -> str:
    """Привести строку к каноническому виду для разбора."""
    if raw is None:
        return ""
    s = unicodedata.normalize("NFKC", str(raw))
    s = s.translate(_DASHES)
    s = s.translate(_LOOKALIKE_DIGITS)
    s = s.replace("ё", "е").replace("Ё", "Е")
    s = s.replace("\u00a0", " ")
    return s.strip()


def _is_emptyish(s: str) -> bool:
    return all(ch in _EMPTY_CHARS for ch in s)


def _has_letters(s: str) -> bool:
    return any(ch.isalpha() for ch in s)


def _strip_absence(s: str) -> tuple[str, bool]:
    """Убрать маркеры отсутствия; вернуть (остаток, найден_ли_маркер)."""
    found = False

    def repl(m: re.Match) -> str:
        nonlocal found
        found = True
        return " "

    rest = _ABSENCE_RE.sub(repl, s)
    return rest, found


def normalize_cell(
    raw: str | None,
    *,
    is_final: bool = False,
    ocr_confidence: float | None = None,
    min_confidence: float = 0.60,
) -> ParsedCell:
    """Разобрать сырой текст одной ячейки.

    ``ocr_confidence`` — уверенность OCR-движка (0..1), если есть: итоговая
    уверенность берётся как минимум из эвристики и OCR.
    """
    text = preprocess(raw)
    is_final = bool(is_final)

    if not text or _is_emptyish(text):
        base = 0.99 if not text else 0.95
        return _finish(raw, [], is_final, base, REASON_EMPTY, (), ocr_confidence, min_confidence, clean=True)

    # 1. Маркеры отсутствия.
    rest, has_absence = _strip_absence(text)
    digits_all = [int(ch) for ch in rest if ch.isdigit()]
    leftover_letters = [ch for ch in rest if ch.isalpha()]
    if has_absence:
        if digits_all:
            # Противоречие: и оценка, и пометка «не был» — нужно решение человека.
            return _finish(raw, [], is_final, 0.35, REASON_AMBIGUOUS, (), ocr_confidence, min_confidence, clean=False)
        return _finish(raw, [], is_final, 0.95, REASON_ABSENCE, (), ocr_confidence, min_confidence, clean=True)

    # 2. Неизвестные буквы (подпись, «осв», и т.п.) — пусто + проверка.
    if leftover_letters:
        # Строка вида "4 нб" уже обработана выше; здесь только буквы без цифр
        # или цифры с буквами — в любом случае доверять нельзя.
        if digits_all:
            return _finish(raw, [], is_final, 0.30, REASON_UNKNOWN_TEXT, (), ocr_confidence, min_confidence, clean=False)
        return _finish(raw, [], is_final, 0.20, REASON_UNKNOWN_TEXT, (), ocr_confidence, min_confidence, clean=False)

    # 3. Только цифры и разделители/шум.
    stray = [ch for ch in rest if not ch.isdigit() and ch not in _SEPARATORS and ch not in _NOISE_CHARS]
    if stray:
        return _finish(raw, [], is_final, 0.30, REASON_UNKNOWN_TEXT, (), ocr_confidence, min_confidence, clean=False)

    lo, hi = (FINAL_MIN, FINAL_MAX) if is_final else (REGULAR_MIN, REGULAR_MAX)
    values: list[int] = []
    rejected: list[int] = []
    for d in digits_all:
        if lo <= d <= hi:
            values.append(d)
        else:
            rejected.append(d)

    if not values:
        return _finish(raw, [], is_final, 0.40, REASON_INVALID_DIGIT, tuple(rejected), ocr_confidence, min_confidence, clean=False)

    # Эвристика уверенности: одиночная чистая цифра — максимальная,
    # модификаторы/несколько оценок — чуть ниже, мусорные цифры — низкая.
    compact = re.sub(r"\s+", "", rest)
    if len(values) == 1 and not rejected and re.fullmatch(r"[1-5]", compact):
        base = 0.99
    elif len(values) == 1 and not rejected:
        base = 0.94  # "4+", "4-"
    elif not rejected:
        base = 0.90  # "3+3", "4/4"
    else:
        base = 0.45

    reason = REASON_INVALID_DIGIT if rejected else REASON_OK
    return _finish(raw, values, is_final, base, reason, tuple(rejected), ocr_confidence, min_confidence, clean=not rejected)


def _finish(
    raw: str | None,
    values: list[int],
    is_final: bool,
    base_conf: float,
    reason: str,
    rejected: tuple[int, ...],
    ocr_confidence: float | None,
    min_confidence: float,
    *,
    clean: bool,
) -> ParsedCell:
    conf = base_conf
    if ocr_confidence is not None:
        ocr_conf = max(0.0, min(1.0, float(ocr_confidence)))
        conf = min(base_conf, ocr_conf)
    needs_review = (not clean) or (conf < min_confidence)
    return ParsedCell(
        raw="" if raw is None else str(raw),
        values=tuple(values),
        is_final=is_final,
        confidence=round(conf, 4),
        needs_review=needs_review,
        reason=reason,
        rejected_digits=rejected,
    )


def parse_grades(raw: str | None, *, is_final: bool = False) -> list[int]:
    """Упрощённый интерфейс: только список оценок."""
    return list(normalize_cell(raw, is_final=is_final).values)
