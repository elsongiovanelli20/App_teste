"""Compressão opcional de prosa longa com Microsoft LLMLingua-2 (MIT). DESLIGADA por padrão.

É compressão com perda (remove palavras pouco informativas), então só atua onde não pode estragar o teste:
- só em texto corrido de documentos longos (manual, especificação narrativa), acima de `compress_min_chars`;
- linhas com códigos (REQ-12, SIN-3), números, valores entre aspas, rótulos com ":" e tabelas ("|") passam INTACTAS;
- nunca em fatos de execução, passos, código, JSON ou pareceres.
Requer `pip install llmlingua` (traz torch/transformers) e o modelo baixado na primeira vez. Sem isso, o texto segue sem compressão.
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger("testpilot.ai.compress")
PROTECT = re.compile(r'\b[A-Z]{2,6}-\d+|\d|["“”«»]|\||:\s|\{\{|https?://|/api/|@', re.U)
MODEL = "microsoft/llmlingua-2-xlm-roberta-large-meetingbank"
_comp = None


def _compressor():
    global _comp
    if _comp is None:
        from llmlingua import PromptCompressor
        _comp = PromptCompressor(model_name=MODEL, use_llmlingua2=True, device_map="cpu")
    return _comp


def split_protected(text: str) -> list[tuple[bool, str]]:
    """[(pode_comprimir, bloco)] preservando a ordem: linhas protegidas ficam de fora."""
    out: list[tuple[bool, str]] = []
    for line in text.splitlines():
        ok = len(line) > 80 and not PROTECT.search(line)
        if out and out[-1][0] == ok:
            out[-1] = (ok, out[-1][1] + "\n" + line)
        else:
            out.append((ok, line))
    return out


def compress_prose(text: str, cfg: dict) -> tuple[str, int]:
    """Devolve (texto, tokens economizados estimados). Sem a opção ligada ou sem a biblioteca, devolve o original."""
    if not cfg.get("compress_prose") or len(text) < int(cfg.get("compress_min_chars", 20000)):
        return text, 0
    try:
        comp = _compressor()
    except Exception as e:  # noqa: BLE001
        log.info("LLMLingua indisponível (%s): texto sem compressão", type(e).__name__)
        return text, 0
    rate = float(cfg.get("compress_rate", 0.5))
    parts, saved = [], 0
    for ok, block in split_protected(text):
        if ok and len(block) > 400:
            try:
                r = comp.compress_prompt(block, rate=rate, force_tokens=["\n", ".", "?", "!"])
                parts.append(r["compressed_prompt"])
                saved += max(0, int(r.get("origin_tokens", 0)) - int(r.get("compressed_tokens", 0)))
                continue
            except Exception:  # noqa: BLE001
                pass
        parts.append(block)
    return "\n".join(parts), saved
