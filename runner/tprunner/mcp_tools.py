"""Servidor MCP local (stdio) com as ferramentas de automação do runner — usado por motores externos (PicoClaw)."""
from __future__ import annotations

import json
import os
import tempfile

from mcp.server.mcpserver import MCPServer

from testpilot_kit import TP

mcp = MCPServer(name="testpilot-runner-tools")
_tp = TP()


@mcp.tool()
def testpilot_open(path: str) -> str:
    """Abre uma rota ou URL do app sob teste."""
    _tp.open(path)
    return "ok"


@mcp.tool()
def testpilot_click(label: str) -> str:
    """Clica no botão/link pelo texto (com fallback por OCR)."""
    _tp.click(label)
    return f"ok ({_tp._locator_used})"


@mcp.tool()
def testpilot_fill(label: str, value: str) -> str:
    """Preenche um campo pelo rótulo."""
    _tp.fill(label, value)
    return "ok"


@mcp.tool()
def testpilot_page_text() -> str:
    """Texto visível da página atual."""
    return _tp._ensure_page().inner_text("body")[:8000]


@mcp.tool()
def testpilot_finish(passed: bool, reason: str) -> str:
    """Encerra o caso com o resultado."""
    with open(os.path.join(tempfile.gettempdir(), f"tp_finish_{os.environ.get('TP_CASE_RUN_ID')}.json"), "w", encoding="utf-8") as f:
        json.dump({"passed": passed, "reason": reason}, f)
    return "ok"


if __name__ == "__main__":
    mcp.run()
