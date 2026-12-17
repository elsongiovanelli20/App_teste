"""Notificações para Teams, Slack, Google Chat ou webhook genérico (assinado com HMAC-SHA256).

Eventos: execução com falha ou regressão, execução concluída, gate reprovado, agente aguardando aprovação e
alerta de observabilidade. A URL do webhook é tratada como segredo (fica no cofre; a API só mostra o host).
A entrega é feita pela fila do servidor, com novas tentativas, e cada tentativa fica registrada.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlparse

import httpx

from testpilot.core import queue
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.security import vault

EVENTS = {
    "execution_failed": "Execução com falha ou regressão",
    "execution_finished": "Execução concluída (qualquer resultado)",
    "gate_rejected": "Gate de qualidade reprovado",
    "approval_pending": "Agente aguardando aprovação humana",
    "alert_opened": "Alerta de observabilidade (máquina sem sinal, taxa de sucesso baixa…)",
}
KINDS = {"teams", "slack", "google_chat", "webhook"}
SEVERITY_COLOR = {"bad": "attention", "warn": "warning", "ok": "good", "info": "accent"}


def _check_url(url: str, kind: str) -> str:
    p = urlparse(url or "")
    if p.scheme != "https" and not (kind == "webhook" and p.scheme == "http"):
        raise AppError("bad_url", "Use uma URL https:// (http só para webhook genérico na rede interna)")
    if not p.hostname or p.hostname.startswith("169.254.") or p.hostname == "metadata.google.internal":
        raise AppError("bad_url", "Endereço não permitido")
    return url


async def _put_secret(conn, ref: str, value: str, kind: str, user_id) -> int:
    nonce, ct = vault.encrypt(value.encode(), aad=ref.encode())
    return await conn.fetchval(
        """INSERT INTO sec.secrets (ref, kind, nonce, ciphertext, created_by) VALUES ($1,$2,$3,$4,$5)
           ON CONFLICT (ref) DO UPDATE SET nonce=EXCLUDED.nonce, ciphertext=EXCLUDED.ciphertext, rotated_at=now() RETURNING id""",
        ref, kind, nonce, ct, user_id)


# ---------------- canais ----------------
@capability("notifications.channels_list", permission="settings.manage")
async def channels_list(ctx: Ctx) -> dict:
    """Canais de notificação (sem a URL, que é segredo) e os eventos disponíveis."""
    async with connection() as conn:
        ch = rows(await conn.fetch(
            """SELECT c.id, c.name, c.kind, c.url_host, c.events, c.project_id, p.name project_name, c.enabled, c.created_at,
                      (c.signing_secret_id IS NOT NULL) signed,
                      (SELECT json_build_object('status', d.status, 'at', coalesce(d.sent_at, d.created_at), 'error', d.error)
                         FROM core.notification_deliveries d WHERE d.channel_id=c.id ORDER BY d.id DESC LIMIT 1) last_delivery
               FROM core.notification_channels c LEFT JOIN core.projects p ON p.id=c.project_id ORDER BY c.name"""))
    return {"channels": ch, "events": EVENTS}


@capability("notifications.channel_save", permission="settings.manage", mutates=True)
async def channel_save(ctx: Ctx, name: str, kind: str, events: list[str], url: str | None = None, channel_id: int | None = None,
                       project_id: int | None = None, enabled: bool = True, signing_secret: str | None = None) -> dict:
    """Cria ou altera um canal. A URL só é exigida ao criar (ou para trocar); ela vai para o cofre."""
    if kind not in KINDS:
        raise AppError("bad_kind", "Tipo: teams, slack, google_chat ou webhook")
    events = [e for e in dict.fromkeys(events or []) if e in EVENTS]
    if not events:
        raise AppError("bad_events", "Escolha ao menos um evento")
    name = (name or "").strip()[:80]
    if not name:
        raise AppError("bad_name", "Dê um nome ao canal")
    if url:
        _check_url(url, kind)
    elif not channel_id:
        raise AppError("url_required", "Informe a URL do webhook")
    async with transaction() as conn:
        if channel_id:
            cur = await conn.fetchrow("SELECT * FROM core.notification_channels WHERE id=$1", channel_id)
            if not cur:
                raise NotFound("channel_not_found", "Canal não encontrado")
        else:
            cur = None
        cid = channel_id or await conn.fetchval("SELECT nextval(pg_get_serial_sequence('core.notification_channels','id'))")
        url_sid = await _put_secret(conn, f"cofre://notificacoes/{cid}/url", url, "notification", ctx.principal.user_id) if url \
            else cur["url_secret_id"]
        sign_sid = cur["signing_secret_id"] if cur else None
        if signing_secret:
            if len(signing_secret) < 16:
                raise AppError("weak_secret", "Segredo de assinatura: no mínimo 16 caracteres")
            sign_sid = await _put_secret(conn, f"cofre://notificacoes/{cid}/assinatura", signing_secret, "notification", ctx.principal.user_id)
        host = urlparse(url).hostname if url else cur["url_host"]
        if cur:
            r = await conn.fetchrow(
                """UPDATE core.notification_channels SET name=$2, kind=$3, events=$4, project_id=$5, enabled=$6, url_secret_id=$7,
                       signing_secret_id=$8, url_host=$9 WHERE id=$1 RETURNING id""",
                cid, name, kind, events, project_id, enabled, url_sid, sign_sid, host)
        else:
            r = await conn.fetchrow(
                """INSERT INTO core.notification_channels (id, name, kind, events, project_id, enabled, url_secret_id, signing_secret_id,
                                                        url_host, created_by) OVERRIDING SYSTEM VALUE
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING id""",
                cid, name, kind, events, project_id, enabled, url_sid, sign_sid, host, ctx.principal.user_id)
    return {"id": r["id"], "url_host": host}


@capability("notifications.channel_delete", permission="settings.manage", mutates=True)
async def channel_delete(ctx: Ctx, channel_id: int) -> dict:
    """Remove o canal e os segredos dele do cofre."""
    async with transaction() as conn:
        c = await conn.fetchrow("DELETE FROM core.notification_channels WHERE id=$1 RETURNING url_secret_id, signing_secret_id", channel_id)
        if not c:
            raise NotFound("channel_not_found", "Canal não encontrado")
        await conn.execute("DELETE FROM sec.secrets WHERE id = ANY($1)", [x for x in (c["url_secret_id"], c["signing_secret_id"]) if x])
    return {"ok": True}


@capability("notifications.test", permission="settings.manage", mutates=True)
async def channel_test(ctx: Ctx, channel_id: int) -> dict:
    """Envia uma mensagem de teste agora e devolve o resultado."""
    async with transaction() as conn:
        did = await conn.fetchval("INSERT INTO core.notification_deliveries (channel_id, event, title) VALUES ($1,'test',$2) RETURNING id",
                                  channel_id, "Teste de notificação do Orqion Provixa")
    msg = {"event": "test", "title": "Teste de notificação do Orqion Provixa", "severity": "info",
           "text": "Se você está vendo esta mensagem, o canal está configurado corretamente.", "facts": {}, "link": None}
    return await deliver(did, msg, retry=False)


@capability("notifications.deliveries", permission="settings.manage")
async def deliveries(ctx: Ctx, limit: int = 50) -> list[dict]:
    """Últimas entregas (para conferir o que foi enviado e o que falhou)."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT d.id, d.event, d.title, d.status, d.http_status, d.error, d.attempts, d.created_at, d.sent_at, c.name channel
               FROM core.notification_deliveries d JOIN core.notification_channels c ON c.id=d.channel_id
               ORDER BY d.id DESC LIMIT $1""", max(1, min(int(limit), 200))))


# ---------------- emissão e entrega ----------------
async def emit(conn, event: str, *, project_id: int | None, title: str, text: str = "", severity: str = "info",
               facts: dict | None = None, path: str | None = None) -> int:
    """Gera uma entrega por canal interessado e põe na fila. Chamado dentro da transação do evento."""
    chans = await conn.fetch("SELECT id FROM core.notification_channels WHERE enabled AND $1 = ANY(events) "
                             "AND (project_id IS NULL OR project_id=$2)", event, project_id)
    if not chans:
        return 0
    base = (await conn.fetchval("SELECT value->>'public_url' FROM core.settings WHERE key='notifications'") or "").rstrip("/")
    msg = {"event": event, "title": title[:240], "text": text[:2000], "severity": severity, "facts": facts or {},
           "link": f"{base}/#/{path}" if base and path else None, "project_id": project_id}
    for c in chans:
        did = await conn.fetchval("INSERT INTO core.notification_deliveries (channel_id, event, title) VALUES ($1,$2,$3) RETURNING id",
                                  c["id"], event, msg["title"])
        await queue.enqueue(conn, kind="notify", payload={"delivery_id": did, "message": msg}, priority=30, max_attempts=4)
    return len(chans)


def build_payload(kind: str, m: dict) -> dict:
    facts = [(k, str(v)) for k, v in (m.get("facts") or {}).items() if v not in (None, "")]
    if kind == "teams":   # Workflows / Power Automate: cartão adaptativo
        body = [{"type": "TextBlock", "text": m["title"], "weight": "Bolder", "size": "Medium", "wrap": True,
                 "color": SEVERITY_COLOR.get(m.get("severity"), "default")}]
        if m.get("text"):
            body.append({"type": "TextBlock", "text": m["text"], "wrap": True})
        if facts:
            body.append({"type": "FactSet", "facts": [{"title": k, "value": v} for k, v in facts]})
        card = {"type": "AdaptiveCard", "$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "version": "1.4", "body": body}
        if m.get("link"):
            card["actions"] = [{"type": "Action.OpenUrl", "title": "Abrir no Provixa", "url": m["link"]}]
        return {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": card}]}
    lines = "\n".join(f"• {k}: {v}" for k, v in facts)
    if kind == "slack":
        blocks = [{"type": "header", "text": {"type": "plain_text", "text": m["title"][:150]}}]
        if m.get("text") or lines:
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(x for x in (m.get("text"), lines) if x)[:2900]}})
        if m.get("link"):
            blocks.append({"type": "actions", "elements": [{"type": "button", "text": {"type": "plain_text", "text": "Abrir no Provixa"}, "url": m["link"]}]})
        return {"text": m["title"], "blocks": blocks}
    if kind == "google_chat":
        return {"text": "\n".join(x for x in (f"*{m['title']}*", m.get("text"), lines, m.get("link")) if x)}
    return {"event": m["event"], "title": m["title"], "text": m.get("text"), "severity": m.get("severity"),
            "facts": m.get("facts"), "link": m.get("link"), "project_id": m.get("project_id"), "sent_at": int(time.time())}


async def deliver(delivery_id: int, msg: dict, *, transport=None, retry: bool = True) -> dict:
    """Envia uma entrega. Erros de rede/5xx levantam exceção (a fila tenta de novo); 4xx falha de vez."""
    from testpilot.services.admin import secret_value
    async with connection() as conn:
        d = await conn.fetchrow("SELECT d.id, d.status, c.kind, c.url_secret_id, c.signing_secret_id, c.enabled FROM core.notification_deliveries d "
                                "JOIN core.notification_channels c ON c.id=d.channel_id WHERE d.id=$1", delivery_id)
        if not d or d["status"] == "sent":
            return {"ok": True, "skipped": True}
        url = await secret_value(conn, secret_id=d["url_secret_id"])
        sign = await secret_value(conn, secret_id=d["signing_secret_id"]) if d["signing_secret_id"] else None
    body = json.dumps(build_payload(d["kind"], msg), ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json", "User-Agent": "OrqionProvixa-Notify/1.3"}
    if d["kind"] == "webhook":
        ts = str(int(time.time()))
        headers["X-Provixa-Event"] = msg["event"]
        headers["X-Provixa-Delivery"] = str(delivery_id)
        headers["X-Provixa-Timestamp"] = ts
        if sign:   # assinatura sobre "timestamp.corpo": o receptor rejeita reenvio velho e corpo alterado
            headers["X-Provixa-Signature"] = "sha256=" + hmac.new(sign.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    status, err, code = "failed", None, None
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, transport=transport, trust_env=False) as c:
            r = await c.post(url, content=body, headers=headers)
        code = r.status_code
        if 200 <= code < 300:
            status = "sent"
        else:
            err = f"HTTP {code}"
    except httpx.HTTPError as e:
        err = f"{type(e).__name__}"
    async with connection() as conn:
        await conn.execute("UPDATE core.notification_deliveries SET status=$2, http_status=$3, error=$4, attempts=attempts+1, "
                           "sent_at=CASE WHEN $2='sent' THEN now() END WHERE id=$1", delivery_id, status, code, err)
    if retry and status != "sent" and (code is None or code >= 500 or code == 429):
        raise RuntimeError(f"entrega {delivery_id}: {err}")      # a fila tenta de novo
    return {"ok": status == "sent", "http_status": code, "error": err}
