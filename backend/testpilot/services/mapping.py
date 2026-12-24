"""Mapeamento do app: telas e objetos com estratégias de localização, vindos de 3 fontes que se cruzam:
navegação ao vivo (runner explora o app), imagens das telas (OCR) e código-fonte (data-testid, rotas)."""
from __future__ import annotations

import re
from pathlib import Path

from testpilot.core import queue
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.licensing.manager import license_manager


def _logical(kind: str, label: str) -> str:
    base = re.sub(r"[^A-Za-z0-9]+", " ", label).title().replace(" ", "")[:40] or "Elemento"
    prefix = {"button": "btn", "input": "txt", "select": "cmb", "link": "lnk", "textarea": "txt"}.get(kind, "obj")
    return prefix + base


async def upsert_screen(conn, project_id: int, name: str, route: str | None, origin: str, screenshot: str | None = None) -> int:
    return await conn.fetchval(
        """INSERT INTO map.screens (project_id, name, route, origins, screenshot_path) VALUES ($1,$2,$3,ARRAY[$4],$5)
           ON CONFLICT (project_id, name) DO UPDATE SET route=COALESCE(EXCLUDED.route, map.screens.route),
               origins=(SELECT array_agg(DISTINCT x) FROM unnest(map.screens.origins || EXCLUDED.origins) x),
               screenshot_path=COALESCE(EXCLUDED.screenshot_path, map.screens.screenshot_path)
           RETURNING id""", project_id, name, route, origin, screenshot)


async def upsert_object(conn, project_id: int, screen_id: int, kind: str, label: str, origin: str, locators: list[dict],
                        attributes: dict | None = None) -> int:
    logical = _logical(kind, label)
    oid = await conn.fetchval(
        """INSERT INTO map.objects (project_id, screen_id, logical_name, kind, label, attributes, origins) VALUES ($1,$2,$3,$4,$5,$6,ARRAY[$7])
           ON CONFLICT (screen_id, logical_name) DO UPDATE SET label=EXCLUDED.label, attributes=map.objects.attributes || EXCLUDED.attributes,
               origins=(SELECT array_agg(DISTINCT x) FROM unnest(map.objects.origins || EXCLUDED.origins) x)
           RETURNING id""", project_id, screen_id, logical, kind, label, attributes or {}, origin)
    existing = {(r["strategy"], str(r["value"])) for r in await conn.fetch("SELECT strategy, value FROM map.locators WHERE object_id=$1", oid)}
    prio = await conn.fetchval("SELECT coalesce(max(priority),0) FROM map.locators WHERE object_id=$1", oid)
    order = {"testid": 1, "aria": 2, "css": 3, "xpath": 4, "text": 5, "ocr_text": 6, "image_anchor": 7, "coordinates": 8}
    for loc in sorted(locators, key=lambda x: order.get(x["strategy"], 9)):
        if (loc["strategy"], str(loc["value"])) in existing:
            continue
        prio += 1
        await conn.execute("INSERT INTO map.locators (object_id, priority, strategy, value, confidence) VALUES ($1,$2,$3,$4,$5)",
                           oid, prio, loc["strategy"], loc["value"], loc.get("confidence"))
    strat = {r["strategy"] for r in await conn.fetch("SELECT strategy FROM map.locators WHERE object_id=$1", oid)}
    stability = "high" if strat & {"testid", "aria"} else ("medium" if strat & {"css", "text"} else "low")
    await conn.execute("UPDATE map.objects SET stability=$2 WHERE id=$1", oid, stability)
    return oid


@capability("mapping.start", permission="mapping.run", mutates=True)
async def mapping_start(ctx: Ctx, project_id: int, modes: list[str] | None = None, max_pages: int = 30) -> dict:
    """Inicia o mapeamento: live (runner navega pelo app), image (OCR nos prints enviados) e code (Git analisado)."""
    modes = modes or ["live", "image", "code"]
    if "image" in modes:
        license_manager.ensure_module("visual_ocr")
    if "code" in modes:
        license_manager.ensure_module("code_analysis")
    async with transaction() as conn:
        env = await conn.fetchrow("SELECT base_url FROM core.environments WHERE project_id=$1 ORDER BY id LIMIT 1", project_id)
        mid = await conn.fetchval("INSERT INTO map.runs (project_id, modes, status, started_at) VALUES ($1,$2,'running',now()) RETURNING id",
                                  project_id, modes)
        app_type = await conn.fetchval("SELECT app_type FROM core.projects WHERE id=$1", project_id)
        env = await conn.fetchrow("SELECT base_url, executable FROM core.environments WHERE project_id=$1 ORDER BY id LIMIT 1", project_id)
        if "live" in modes and app_type in ("desktop", "sap_gui") and env and env["executable"]:
            await queue.enqueue(conn, kind="map_app", target="runner", project_id=project_id, requires=["desktop"], priority=60,
                                payload={"map_run_id": mid, "app_kind": "desktop", "executable": env["executable"], "mode": "map"})
        elif "live" in modes and env and env["base_url"]:
            await queue.enqueue(conn, kind="map_app", target="runner", project_id=project_id, requires=["browser"], priority=60,
                                payload={"map_run_id": mid, "base_url": env["base_url"], "max_pages": max_pages, "mode": "map"})
    stats = {}
    if "code" in modes:
        stats["code"] = await map_from_code(project_id)
    if "image" in modes:
        stats["image"] = await map_from_images(project_id)
    async with connection() as conn:
        await conn.execute("UPDATE map.runs SET stats=stats || $2 WHERE id=$1", mid, stats)
    return {"map_run_id": mid, "stats": stats, "live": "live" in modes}


async def map_from_code(project_id: int) -> dict:
    async with transaction() as conn:
        ents = await conn.fetch("""SELECT e.kind, e.name, e.file_path FROM kb.code_entities e JOIN kb.git_repos g ON g.id=e.repo_id
                                   WHERE g.project_id=$1 AND e.kind IN ('route','test_id')""", project_id)
        n = 0
        for e in ents:
            if e["kind"] == "route":
                await upsert_screen(conn, project_id, e["name"], e["name"], "code")
            else:
                sid = await upsert_screen(conn, project_id, Path(e["file_path"]).stem, None, "code")
                kind = "button" if re.search(r"btn|button|salvar|enviar|aprovar", e["name"], re.I) else "input"
                await upsert_object(conn, project_id, sid, kind, e["name"].replace("-", " "), "code",
                                    [{"strategy": "testid", "value": {"selector": e["name"]}}])
                n += 1
    return {"objects": n, "routes": sum(1 for e in ents if e["kind"] == "route")}


async def map_from_images(project_id: int) -> dict:
    from testpilot.services.vision import ocr_available, ocr_image
    if not ocr_available():
        return {"skipped": "OCR não instalado (pip install rapidocr-onnxruntime opencv-python-headless)"}
    n = 0
    async with transaction() as conn:
        for s in await conn.fetch("SELECT id, title, file_path FROM kb.sources WHERE project_id=$1 AND kind='screenshot'", project_id):
            items = ocr_image(Path(s["file_path"]).read_bytes())
            sid = await upsert_screen(conn, project_id, Path(s["title"]).stem, None, "image", s["file_path"])
            for it in items:
                txt = it["text"].strip()
                if len(txt) < 2 or len(txt) > 40:
                    continue
                kind = "button" if re.search(r"^(salvar|enviar|cancelar|aprovar|novo|entrar|buscar|filtrar|ok|confirmar)", txt, re.I) else "label"
                x1, y1, x2, y2 = it["box"]
                await upsert_object(conn, project_id, sid, kind, txt, "image",
                                    [{"strategy": "ocr_text", "value": {"text": txt, "offset": [0, 0] if kind == "button" else [0, 22]},
                                      "confidence": it["confidence"]},
                                     {"strategy": "coordinates", "value": {"x": (x1 + x2) / 2, "y": (y1 + y2) / 2, "relative_to": "window"}}])
                n += 1
    return {"objects": n}


async def store_live_result(project_id: int, map_run_id: int, pages: list[dict]) -> dict:
    """Grava telas e objetos vindos da exploração (web ou desktop), com recortes de imagem em mapeamento/ancoras."""
    import base64
    from testpilot.services.admin import project_dir
    async with connection() as conn:
        key = await conn.fetchval("SELECT key FROM core.projects WHERE id=$1", project_id)
    base = (await project_dir(key)) / "mapeamento"
    (base / "ancoras").mkdir(parents=True, exist_ok=True)
    (base / "telas").mkdir(parents=True, exist_ok=True)
    n = anchors = 0
    async with transaction() as conn:
        for p in pages:
            shot = None
            if p.get("screenshot_b64"):
                shot = base / "telas" / ((re.sub(r"[^\w-]+", "_", p["route"]).strip("_") or "inicio") + ".png")
                shot.write_bytes(base64.b64decode(p["screenshot_b64"]))
            sid = await upsert_screen(conn, project_id, p.get("title") or p["route"], p["route"], "live", str(shot) if shot else None)
            for el in p.get("elements", []):
                locs = []
                if el.get("automation_id") or el.get("control_type"):  # desktop (UI Automation)
                    locs.append({"strategy": "uia", "value": {"auto_id": el.get("automation_id"), "title": el.get("label") or None,
                                                               "control_type": el.get("control_type")}})
                if el.get("testid"):
                    locs.append({"strategy": "testid", "value": {"selector": el["testid"]}})
                if el.get("label") and el.get("aria"):
                    locs.append({"strategy": "aria", "value": {"selector": f"[aria-label=\"{el['label']}\"]"}})
                if el.get("css"):
                    locs.append({"strategy": "css", "value": {"selector": el["css"]}})
                if el.get("xpath"):
                    locs.append({"strategy": "xpath", "value": {"selector": el["xpath"]}})
                if el.get("label"):
                    locs.append({"strategy": "text", "value": {"text": el["label"]}})
                label = el.get("label") or el.get("name") or el.get("testid") or el.get("automation_id") or "elemento"
                anchor = None
                if el.get("image_b64"):
                    anchor = base / "ancoras" / f"{sid}_{re.sub(r'[^A-Za-z0-9]+', '_', label)[:40]}_{el.get('idx', n)}.png"
                    anchor.write_bytes(base64.b64decode(el["image_b64"]))
                    locs.append({"strategy": "image_anchor", "value": {"image": f"ancoras/{anchor.name}", "threshold": 0.85}})
                    anchors += 1
                if el.get("bbox"):
                    b = el["bbox"]
                    locs.append({"strategy": "coordinates", "value": {"x": b["x"] + b["w"] / 2, "y": b["y"] + b["h"] / 2,
                                                                      "relative_to": "window" if p.get("kind") == "desktop" else "viewport"}})
                oid = await upsert_object(conn, project_id, sid, el["kind"], label, "live", locs,
                                          {k: el[k] for k in ("name", "type", "options", "id", "class_name", "placeholder", "hint") if el.get(k)})
                await conn.execute("UPDATE map.objects SET bbox=$2, tab_index=$3, anchor_path=COALESCE($4, anchor_path) WHERE id=$1",
                                   oid, el.get("bbox"), el.get("tab_index"), str(anchor) if anchor else None)
                n += 1
        await conn.execute("UPDATE map.runs SET status='finished', finished_at=now(), stats=stats || $2 WHERE id=$1",
                           map_run_id, {"live": {"pages": len(pages), "objects": n, "image_anchors": anchors}})
    return {"pages": len(pages), "objects": n, "image_anchors": anchors}


@capability("mapping.screens", permission="projects.read")
async def mapping_screens(ctx: Ctx, project_id: int) -> list[dict]:
    """Telas descobertas com origem (live/image/code) e quantidade de objetos."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT s.id, s.name, s.route, s.origins, s.out_of_scope, s.screenshot_path,
                      (SELECT count(*) FROM map.objects o WHERE o.screen_id=s.id) objects
               FROM map.screens s WHERE s.project_id=$1 ORDER BY s.route NULLS LAST, s.name""", project_id))


@capability("mapping.objects", permission="projects.read")
async def mapping_objects(ctx: Ctx, screen_id: int) -> list[dict]:
    """Objetos da tela com estabilidade e estratégias de localização em ordem."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT o.id, o.logical_name, o.kind, o.label, o.stability, o.origins, o.attributes, o.bbox, o.tab_index, o.anchor_path,
                      coalesce(json_agg(json_build_object('priority', l.priority, 'strategy', l.strategy, 'value', l.value,
                               'confidence', l.confidence) ORDER BY l.priority) FILTER (WHERE l.id IS NOT NULL), '[]') locators
               FROM map.objects o LEFT JOIN map.locators l ON l.object_id=o.id WHERE o.screen_id=$1 GROUP BY o.id ORDER BY o.id""", screen_id))


@capability("mapping.set_scope", permission="mapping.run", mutates=True)
async def mapping_set_scope(ctx: Ctx, screen_id: int, out_of_scope: bool) -> dict:
    """Marca uma tela como fora do escopo dos testes."""
    async with connection() as conn:
        await conn.execute("UPDATE map.screens SET out_of_scope=$2 WHERE id=$1", screen_id, out_of_scope)
    return {"ok": True}


@capability("mapping.rename_object", permission="mapping.run", mutates=True)
async def mapping_rename_object(ctx: Ctx, object_id: int, logical_name: str) -> dict:
    """Renomeia o nome lógico do objeto (usado no código gerado)."""
    async with connection() as conn:
        return row(await conn.fetchrow("UPDATE map.objects SET logical_name=$2 WHERE id=$1 RETURNING id, logical_name", object_id, logical_name))


@capability("mapping.runs", permission="projects.read")
async def mapping_runs(ctx: Ctx, project_id: int) -> list[dict]:
    """Histórico de mapeamentos."""
    async with connection() as conn:
        return rows(await conn.fetch("SELECT * FROM map.runs WHERE project_id=$1 ORDER BY id DESC LIMIT 20", project_id))
