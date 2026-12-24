# Componentes de terceiros: todos open source, sem custo de licença

Nenhum componente exige pagamento ou licença comercial. Todos permitem uso comercial em produto fechado.

| Componente | Uso | Licença |
|---|---|---|
| Python 3.12 | runtime | PSF |
| PostgreSQL 15/16 | banco | PostgreSQL (tipo BSD) |
| FastAPI, Starlette, Pydantic, pydantic-settings | API | MIT |
| uvicorn, h11, httptools, websockets, watchfiles | servidor HTTP | BSD-3 / MIT |
| asyncpg | driver do PostgreSQL (escolhido no lugar do psycopg, que é LGPL) | Apache-2.0 |
| mcp (Model Context Protocol SDK) | servidor MCP | MIT |
| httpx | clientes de IA e runner | BSD-3 |
| cryptography | Ed25519, AES-256-GCM | Apache-2.0 / BSD |
| argon2-cffi, PyJWT, pyotp | senhas, sessões, MFA | MIT |
| croniter, tzdata | agendamentos | MIT / Apache-2.0 |
| pypdf, python-docx, openpyxl | leitura de documentos e exportação XLSX | BSD-3 / MIT / MIT |
| psutil | telemetria das máquinas | BSD-3 |
| pywin32, comtypes | serviço/DPAPI/COM | PSF / MIT |
| pytest | execução dos scripts determinísticos | MIT |
| Playwright (Python) | automação web | Apache-2.0 |
| pywinauto | automação desktop (UI Automation) | BSD-3 |
| OpenCV (opencv-python) | clique por imagem | Apache-2.0 |
| RapidOCR + ONNX Runtime | OCR local | Apache-2.0 / MIT |
| NumPy, Pillow | imagens | BSD-3 / MIT-CMU (HPND) |
| React, Vite, TypeScript | interface | MIT / MIT / Apache-2.0 |
| Tkinter (Tcl/Tk) | interface do gerador de licenças | PSF / BSD |
| NSIS | instalador | zlib |
| PicoClaw (opcional, não incluído) | orquestrador de agente leve via MCP | MIT |
| FreeFall 0.3 (opcional, não incluído) | agente de tela (motor de agente "freefall"), num ambiente Python isolado | MIT |
| websockets | cliente do protocolo do FreeFall no runner | BSD-3 |

Modelos de IA locais (Ollama, LM Studio, vLLM) são opcionais e instalados à parte. Verifique a licença de cada modelo escolhido. Llama, Qwen e Mistral têm licenças próprias, e a maioria permite uso comercial.
