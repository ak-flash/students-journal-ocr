"""OCR через внешний OpenAI-совместимый API (OpenAI, OpenRouter, vLLM, LM Studio, ...).

Запрос уходит по HTTP на ``{OPENAI_BASE_URL}/chat/completions`` с картинкой в
data-URL (JPEG после предобработки ``app.imaging.preprocess.prepare_for_vlm``),
поэтому не нужен GPU/мощный CPU. Фото отправляется как есть (без обезличивания).

Ответ модели проверяется на единый формат (``app.ocr.prompt``: ключи columns,
students, cells), при отклонении делается один повтор с напоминанием о схеме,
затем результат канонизируется (``canonicalize_result``).
"""
from __future__ import annotations

import base64
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import cv2
import httpx

from app.imaging.preprocess import prepare_for_vlm
from app.ocr.base import OcrError, OcrResult, canonicalize_result, parse_vlm_json
from app.ocr.prompt import VLM_PROMPT

PREPROCESS_MODES = ("none", "enhance")
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_RETRY_DELAY_SECONDS = 60.0

_SCHEMA_REMINDER = (
    "\n\nОтвет не соответствует схеме ({reason}). Верни только один валидный JSON-объект "
    "без markdown и текста вокруг, ровно с ключами columns, students, cells."
)


class OpenAiCompatOcr:
    """Адаптер VLM через OpenAI-совместимый ``/chat/completions``."""

    name = "openai"

    def __init__(
        self,
        *,
        base_url: str = "https://api.openai.com/v1",
        api_key: str = "",
        model: str = "gpt-4o-mini",
        timeout: float = 600.0,
        max_side: int = 1600,
        preprocess: str = "enhance",
        detail: str = "high",
        json_mode: bool = True,
        reasoning_effort: str = "",
        label: str | None = None,
        max_retries: int = 2,
        retry_backoff: float = 1.0,
        transport: httpx.BaseTransport | None = None,
        prompt: str = VLM_PROMPT,
    ) -> None:
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self.api_key = api_key or ""
        self.model = model
        # Подпись для UI/кандидатов (например, при двух провайдерах с одинаковым именем модели).
        self.label = (label or model).strip() or model
        self.timeout = timeout
        self.max_side = max_side
        self.preprocess = (preprocess or "enhance").strip().lower()
        if self.preprocess not in PREPROCESS_MODES:
            self.preprocess = "enhance"
        self.detail = (detail or "").strip()
        self.json_mode = bool(json_mode)
        # Усилие reasoning-модели (none | low | medium | high | xhigh); пусто — не передавать.
        self.reasoning_effort = (reasoning_effort or "").strip().lower()
        self.max_retries = max(0, int(max_retries))
        self.retry_backoff = max(0.0, float(retry_backoff))
        self.prompt = prompt
        self._transport = transport  # для тестов (httpx.MockTransport)

    # ------------------------------------------------------------------ image
    def _encode_image(self, image_path: str | Path) -> tuple[str, dict[str, Any]]:
        """Подготовить изображение (исходное фото, без обезличивания): base64 JPEG + параметры."""
        prep = prepare_for_vlm(image_path, mode=self.preprocess, max_side=self.max_side)
        ok, buf = cv2.imencode(".jpg", prep.image, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        if not ok:
            raise OcrError(f"Не удалось закодировать изображение {image_path}")
        info = {
            "mode": prep.mode,
            "width": prep.width,
            "height": prep.height,
            "deskew_angle": prep.deskew_angle,
            "scale": prep.scale,
        }
        return base64.b64encode(buf.tobytes()).decode("ascii"), info

    # -------------------------------------------------------------------- api
    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _payload(
        self, image_b64: str, prompt: str, *, json_mode: bool, detail: str, reasoning_effort: str = ""
    ) -> dict[str, Any]:
        image_url: dict[str, Any] = {"url": f"data:image/jpeg;base64,{image_b64}"}
        if detail:
            image_url["detail"] = detail
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": image_url},
                    ],
                }
            ],
            "temperature": 0,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort
        return payload

    def _retry_delay(self, resp: httpx.Response, attempt: int) -> float:
        """Задержка перед повтором: Retry-After (секунды/дата) или экспоненциальный backoff."""
        header = (resp.headers.get("retry-after") or "").strip()
        delay: float | None = None
        if header:
            try:
                delay = float(header)
            except ValueError:
                try:
                    target = parsedate_to_datetime(header)
                    if target.tzinfo is None:
                        target = target.replace(tzinfo=timezone.utc)
                    delay = (target - datetime.now(timezone.utc)).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    delay = None
        if delay is None or delay < 0:
            delay = self.retry_backoff * (2 ** attempt)
        return min(max(0.0, delay), MAX_RETRY_DELAY_SECONDS)

    def _chat(self, image_b64: str, prompt: str) -> tuple[str, str]:
        """Запрос к провайдеру: (текст ответа, finish_reason).

        При 429/5xx делается до ``max_retries`` повторов с backoff и учётом
        заголовка Retry-After; 400/422 один раз повторяются без необязательных
        параметров (response_format/detail/reasoning_effort).
        """
        url = f"{self.base_url}/chat/completions"
        json_mode = self.json_mode
        detail = self.detail
        effort = self.reasoning_effort
        try:
            with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                for attempt in range(self.max_retries + 1):
                    resp = client.post(
                        url,
                        json=self._payload(
                            image_b64, prompt, json_mode=json_mode, detail=detail, reasoning_effort=effort
                        ),
                        headers=self._headers(),
                    )
                    if resp.status_code in (400, 422) and (json_mode or detail or effort):
                        # Провайдер не поддерживает response_format / detail / reasoning_effort —
                        # повторяем без них.
                        json_mode, detail, effort = False, "", ""
                        resp = client.post(
                            url,
                            json=self._payload(
                                image_b64, prompt, json_mode=json_mode, detail=detail, reasoning_effort=effort
                            ),
                            headers=self._headers(),
                        )
                    if resp.status_code in RETRYABLE_STATUS and attempt < self.max_retries:
                        time.sleep(self._retry_delay(resp, attempt))
                        continue
                    if resp.status_code >= 400:
                        body = (resp.text or "").strip().replace("\n", " ")[:300]
                        raise OcrError(f"Провайдер {self.base_url} вернул {resp.status_code}: {body}")
                    data = resp.json()
                    break
                else:  # pragma: no cover - цикл всегда выходит через break/raise
                    raise OcrError(f"Провайдер {self.base_url} не ответил после повторов")
        except httpx.HTTPError as exc:
            raise OcrError(f"Провайдер недоступен ({self.base_url}): {exc}") from exc
        except ValueError as exc:
            raise OcrError("Провайдер вернул не-JSON ответ") from exc

        try:
            choice = data["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise OcrError(f"Неожиданный формат ответа провайдера: {str(data)[:200]}") from exc
        finish_reason = str(choice.get("finish_reason") or "")
        if isinstance(content, list):
            # Некоторые провайдеры возвращают content частями.
            parts = []
            for part in content:
                if isinstance(part, dict):
                    parts.append(str(part.get("text") or part.get("content") or ""))
                elif isinstance(part, str):
                    parts.append(part)
            content = "".join(parts)
        return str(content or ""), finish_reason

    # -------------------------------------------------------------- recognize
    def recognize(
        self,
        image_path: str | Path,
        *,
        layout: Any | None = None,
        progress: Any | None = None,
    ) -> OcrResult:
        image_b64, prep_info = self._encode_image(image_path)
        if progress is not None:
            progress("ocr", f"модель {self.label}: отправка запроса")
        content, finish_reason = self._chat(image_b64, self.prompt)
        if progress is not None:
            progress("ocr", f"модель {self.label}: ответ получен, разбор JSON")
        try:
            result = parse_vlm_json(content, engine=self.name, strict=True)
        except ValueError as exc:
            if finish_reason == "length":
                # Ответ обрезан лимитом токенов (обычно reasoning-модель тратит бюджет на
                # «размышления»): повтор с тем же промптом даст тот же обрезанный ответ.
                raise OcrError(
                    f"Модель {self.label} обрезала ответ по лимиту токенов (finish_reason=length), "
                    f"JSON не поместился целиком ({exc}). Укажите OPENAI_REASONING_EFFORT=none "
                    "или уменьшите OPENAI_MAX_SIDE."
                ) from exc
            # Один повтор с явным напоминанием про единый JSON-формат.
            try:
                if progress is not None:
                    progress("retry", f"модель {self.label}: повтор запроса ({exc})")
                content, finish_reason = self._chat(
                    image_b64, self.prompt + _SCHEMA_REMINDER.format(reason=exc)
                )
                result = parse_vlm_json(content, engine=self.name, strict=True)
            except ValueError as exc2:
                raise OcrError(f"VLM вернула ответ не по схеме JSON дважды: {exc2}") from exc2

        result = canonicalize_result(result)
        result.raw = {
            "content": content,
            "parsed": result.raw,
            "model": self.model,
            "label": self.label,
            "base_url": self.base_url,
            "preprocess": prep_info,
            "finish_reason": finish_reason,
        }
        return result


def healthcheck(base_url: str = "https://api.openai.com/v1", api_key: str = "", timeout: float = 5.0) -> bool:
    """Проверить доступность OpenAI-совместимого провайдера (GET /models)."""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.get(f"{base_url.rstrip('/')}/models", headers=headers)
            return r.status_code == 200
    except httpx.HTTPError:
        return False
