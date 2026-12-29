"""OCR-адаптеры: внешний OpenAI-совместимый API, ансамбль, stub."""
from app.ocr.base import (
    OcrAdapter,
    OcrCell,
    OcrColumn,
    OcrError,
    OcrResult,
    OcrStudent,
    canonicalize_result,
    parse_vlm_json,
)
from app.ocr.ensemble import EnsembleOcr, merge_results
from app.ocr.factory import get_ocr_adapter
from app.ocr.openai_compat import OpenAiCompatOcr
from app.ocr.prompt import OCR_JSON_SCHEMA, VLM_PROMPT
from app.ocr.providers import (
    ProviderConfig,
    ProviderGroup,
    group_providers,
    openai_providers,
    provider_labels,
)
from app.ocr.stub import StubOcrAdapter, sidecar_path

__all__ = [
    "EnsembleOcr",
    "OCR_JSON_SCHEMA",
    "OcrAdapter",
    "OcrCell",
    "OcrColumn",
    "OcrError",
    "OcrResult",
    "OcrStudent",
    "OpenAiCompatOcr",
    "ProviderConfig",
    "ProviderGroup",
    "StubOcrAdapter",
    "VLM_PROMPT",
    "canonicalize_result",
    "get_ocr_adapter",
    "group_providers",
    "merge_results",
    "openai_providers",
    "parse_vlm_json",
    "provider_labels",
    "sidecar_path",
]
