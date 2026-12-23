"""Diagramas (Mermaid) para PDD/SDD, gerados dos fatos levantados: não dependem da IA e não inventam elementos.

PDD: visão do processo (atores → áreas), fluxograma de cada fluxo, navegação entre telas, estados do processo.
SDD: arquitetura em camadas (C4 nível contêiner), padrões de arquitetura detectados no código, sequência do caminho
feliz com as chamadas de API observadas, modelo de dados (ER).
"""
from __future__ import annotations

import re
import unicodedata

MAX_NODES = 40


def _id(prefix: str, s: str, seen: dict) -> str:
    base = re.sub(r"[^a-zA-Z0-9]", "_", unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode())[:24] or "n"
    key = f"{prefix}_{base}"
    if key in seen and seen[key] != s:
        key = f"{key}_{len(seen)}"
    seen[key] = s
    return key


def _lbl(s) -> str:
    s = str(s or "").replace('"', "'").replace("\n", " ").strip()
    s = re.sub(r"[<>{}\[\]|#;`]", " ", s)
    return (s[:60] + "…") if len(s) > 60 else s


def block(title: str, code: str, note: str = "") -> str:
    return f"### {title}\n\n```mermaid\n{code}\n```\n" + (f"\n_{note}_\n" if note else "")


# ---------------- PDD ----------------
def process_overview(f: dict) -> str | None:
    areas = f.get("areas") or []
    if not areas:
        return None
    seen: dict = {}
    lines = ["flowchart LR"]
    for a in areas[:12]:
        actor = a.get("persona") or "Usuário"
        aid, rid = _id("ator", actor, seen), _id("area", a["name"], seen)
        lines.append(f'  {aid}(["👤 {_lbl(actor)}"]) --> {rid}["{_lbl(a["name"])}"]')
        if a.get("goal"):
            gid = _id("obj", a["name"], seen)
            lines.append(f'  {rid} -.-> {gid}(("{_lbl(a["goal"])}"))')
    return block("Visão do processo (atores e áreas)", "\n".join(lines))


def flow_charts(f: dict) -> list[str]:
    out = []
    for a in f.get("areas") or []:
        for fl in (a.get("flows") or [])[:6]:
            if not isinstance(fl, dict) or not fl.get("steps"):
                continue
            steps = [s for s in fl["steps"] if str(s).strip()][:MAX_NODES]
            lines = ["flowchart TD", '  ini(["Início"])']
            prev = "ini"
            for i, st in enumerate(steps, 1):
                txt = _lbl(st)
                low = txt.lower()
                shape = f'{{"{txt}"}}' if re.match(r"^(se |caso |verificar|validar|conferir)", low) else f'["{txt}"]'
                lines.append(f"  s{i}{shape}")
                lines.append(f"  {prev} --> s{i}")
                prev = f"s{i}"
            lines += ['  fim(["Fim"])', f"  {prev} --> fim"]
            out.append(block(f"Fluxo: {a['name']} · {fl.get('name') or 'principal'}", "\n".join(lines),
                             "Losangos = decisões/verificações citadas no passo."))
    return out


def screen_navigation(f: dict) -> str | None:
    telas = list((f.get("telas") or {}).items())[:MAX_NODES]
    if len(telas) < 2:
        return None
    seen: dict = {}
    lines = ["flowchart LR"]
    ids = []
    for key, t in telas:
        tid = _id("t", key, seen)
        ids.append(tid)
        n = len(t.get("campos") or {})
        req = sum(1 for c in (t.get("campos") or {}).values() if c.get("required"))
        lines.append(f'  {tid}["{_lbl(t.get("titulo") or key)}<br/>{n} campos · {req} obrigatórios"]')
    for i in range(len(telas) - 1):
        btn = next((b for b in (telas[i][1].get("botoes") or []) if re.search(r"pr[oó]x|avan|continu|salv|envi|confirm|entrar", b, re.I)), "")
        lines.append(f"  {ids[i]} -->" + (f'|"{_lbl(btn)}"|' if btn else "") + f" {ids[i + 1]}")
    return block("Navegação entre telas (na ordem observada nos testes)", "\n".join(lines),
                 "Ordem em que as telas foram percorridas; o rótulo da seta é o botão de avanço encontrado na tela.")


STATE_FIELD = re.compile(r"status|situa[cç][aã]o|etapa|fase|estado", re.I)


def state_diagrams(f: dict) -> list[str]:
    out, done = [], set()
    for t in (f.get("telas") or {}).values():
        for name, c in (t.get("campos") or {}).items():
            opts = [o for o in (c.get("options") or []) if o and not re.match(r"^(selecione|escolha|--)", o, re.I)]
            if not STATE_FIELD.search(name) or len(opts) < 2 or name in done:
                continue
            done.add(name)
            seen: dict = {}
            ids = [_id("st", o, seen) for o in opts[:15]]
            lines = ["stateDiagram-v2"] + [f'  state "{_lbl(o)}" as {i}' for o, i in zip(opts, ids)]
            lines.append(f"  [*] --> {ids[0]}")
            lines += [f"  {ids[i]} --> {ids[i + 1]}" for i in range(len(ids) - 1)]
            lines.append(f"  {ids[-1]} --> [*]")
            out.append(block(f"Estados: {name}", "\n".join(lines),
                             "(inferido) Ordem das opções da lista; confirme as transições reais com a área de negócio."))
    return out


def pdd_diagrams(f: dict) -> str:
    parts = [p for p in [process_overview(f), *flow_charts(f), screen_navigation(f), *state_diagrams(f)] if p]
    return "\n".join(parts) if parts else "_Sem dados suficientes para diagramas: cadastre as áreas do escopo e rode um teste._\n"


# ---------------- SDD ----------------
PATTERNS = [
    ("MVC / Controllers", r"controller"), ("Camada de serviço (Service Layer)", r"service"),
    ("Repositório (Repository)", r"repositor|/dao/|dao\."), ("Modelos/ORM", r"/models?/|entity|entities|schema"),
    ("API REST", r"/api/|routes?/|router"), ("SPA (componentes)", r"\.(tsx|jsx|vue|svelte)$|components?/"),
    ("Estado global (Store)", r"store|redux|pinia|vuex|zustand"), ("Middleware", r"middleware|interceptor|filter"),
    ("Injeção de dependência", r"inject|provider|container"), ("Mensageria/Eventos", r"queue|kafka|rabbit|event|consumer|producer"),
    ("Testes automatizados", r"test|spec"),
]


def detect_patterns(f: dict) -> list[tuple[str, int]]:
    files = set()
    for kind in (f.get("codigo") or {}).values():
        if isinstance(kind, dict):
            files.update(str(v).lower().replace("\\", "/") for v in kind.values())
    found = []
    for name, rx in PATTERNS:
        n = sum(1 for p in files if re.search(rx, p))
        if n:
            found.append((name, n))
    return found


def _api_groups(f: dict) -> dict[str, list[str]]:
    eps = list((f.get("api_observada") or {}).keys()) + list(((f.get("codigo") or {}).get("endpoint") or {}).keys())
    groups: dict[str, list[str]] = {}
    for e in eps:
        path = e.split(" ", 1)[-1]
        segs = [s for s in path.split("/") if s and s not in ("api", "v1", "v2") and not s.startswith("{")]
        groups.setdefault(segs[0] if segs else "/", []).append(e)
    return groups


def architecture(f: dict) -> str:
    repo = f.get("repositorio") or {}
    stack = ", ".join(((repo.get("stack") or {}).get("languages") or [])[:4]) or "a confirmar"
    db = f.get("banco") or {}
    groups = _api_groups(f)
    seen: dict = {}
    lines = ["flowchart TB", '  user(["👤 Usuário"])',
             f'  subgraph FE["Frontend · {_lbl(f["projeto"].get("app_type") or "web")}"]',
             f'    ui["Telas ({len(f.get("telas") or {})})<br/>{_lbl(stack)}"]', "  end"]
    lines.append('  subgraph BE["Backend / API"]')
    for g, eps in list(groups.items())[:12]:
        lines.append(f'    {_id("api", g, seen)}["/{_lbl(g)}<br/>{len(eps)} endpoints"]')
    if not groups:
        lines.append('    api_x["API a confirmar<br/>(nenhuma chamada observada)"]')
    lines.append("  end")
    ntab = len(db.get("tables") or {})
    lines.append(f'  dbx[("Banco de dados<br/>{ntab} tabelas")]' if ntab else '  dbx[("Banco de dados<br/>a confirmar")]')
    lines += ["  user --> ui", "  ui -->|HTTPS / JSON| BE", "  BE --> dbx"]
    return block("Arquitetura (contêineres, nível 2 do modelo C4)", "\n".join(lines),
                 "Endpoints agrupados pelo primeiro segmento da rota; origem: chamadas observadas nos testes e rotas do código.")


def patterns_section(f: dict) -> str:
    pats = detect_patterns(f)
    if not pats:
        return "_Conecte o repositório para identificar os padrões de arquitetura._\n"
    seen: dict = {}
    lines = ["mindmap", f'  root(("{_lbl(f["projeto"]["name"])}"))'] + [f'    {_id("p", n, seen)}["{_lbl(n)} ({c})"]' for n, c in pats]
    return block("Padrões de arquitetura identificados no código", "\n".join(lines),
                 "Número = arquivos que seguem o padrão. Detecção por nomes e pastas: confirme com o time técnico.")


def happy_sequence(f: dict) -> str | None:
    api = list((f.get("api_observada") or {}).items())[:14]
    if not api:
        return None
    lines = ["sequenceDiagram", "  actor U as Usuário", "  participant F as Frontend", "  participant A as API", "  participant D as Banco"]
    for ep, v in api:
        m = ep.split(" ", 1)[0].upper()
        st = ",".join((v.get("status") or {}).keys()) if isinstance(v.get("status"), dict) else str(v.get("status") or "")
        lines.append(f"  F->>A: {_lbl(ep)}")
        if m in ("POST", "PUT", "PATCH", "DELETE"):
            lines.append("  A->>D: grava")
        else:
            lines.append("  A->>D: consulta")
        ms = f" · {v.get('ms')} ms" if v.get("ms") else ""
        lines.append(f"  A-->>F: {_lbl(st)}{ms}")
    lines.insert(5, "  U->>F: percorre o fluxo")
    return block("Sequência do caminho feliz (chamadas observadas)", "\n".join(lines),
                 "Na ordem em que as chamadas aconteceram nos testes, com o status e o tempo médio de cada uma.")


def er_diagram(f: dict) -> str | None:
    tables = ((f.get("banco") or {}).get("tables")) or {}
    if not tables:
        return None
    names = list(tables)[:25]
    short = {t: re.sub(r"[^A-Za-z0-9_]", "_", t.split(".")[-1]) for t in names}
    lines = ["erDiagram"]
    for t in names:
        cols = list(tables[t]["columns"].items())[:12]
        lines.append(f"  {short[t]} {{")
        for c, v in cols:
            typ = re.sub(r"[^A-Za-z0-9_]", "_", v["type"])[:20]
            key = " PK" if c == "id" else (" FK" if c.endswith("_id") else "")
            lines.append(f"    {typ} {re.sub(r'[^A-Za-z0-9_]', '_', c)}{key}")
        lines.append("  }")
    for t in names:
        for c in tables[t]["columns"]:
            if c.endswith("_id"):
                ref = c[:-3]
                tgt = next((o for o in names if short[o] in (ref, ref + "s", ref + "es") and o != t), None)
                if tgt:
                    lines.append(f'  {short[tgt]} ||--o{{ {short[t]} : "{c}"')
    return block("Modelo de dados (ER)", "\n".join(lines),
                 "Relações inferidas pelas colunas *_id; até 25 tabelas e 12 colunas por tabela.")


def sdd_diagrams(f: dict) -> str:
    parts = [architecture(f), patterns_section(f), happy_sequence(f), er_diagram(f)]
    return "\n".join(p for p in parts if p)
