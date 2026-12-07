"""OCR e âncoras visuais (opcionais). Usa RapidOCR (Apache-2.0, ONNX, roda em CPU no Windows) se instalado.

Sem o pacote, as funções devolvem listas vazias e o app segue com os demais localizadores.
"""
from __future__ import annotations

from functools import lru_cache


@lru_cache
def _engine():
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]
        return RapidOCR()
    except Exception:  # noqa: BLE001
        return None


def ocr_available() -> bool:
    return _engine() is not None


def ocr_image(data: bytes) -> list[dict]:
    """[{text, box:[x1,y1,x2,y2], confidence}] em coordenadas da imagem."""
    eng = _engine()
    if eng is None:
        return []
    import numpy as np  # vem com onnxruntime
    import cv2  # type: ignore[import-not-found]  # opencv-python-headless (Apache-2.0)
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    res, _ = eng(img)
    out = []
    for box, text, conf in res or []:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        out.append({"text": text, "box": [min(xs), min(ys), max(xs), max(ys)], "confidence": float(conf)})
    return out
