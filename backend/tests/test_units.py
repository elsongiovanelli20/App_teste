"""Testes unitários e de integração com PostgreSQL (sem navegador)."""
import time
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from testpilot.ai import heuristic
from testpilot.licensing.format import LicenseClaims, canonical, join_token
from testpilot.licensing.verifier import LicenseError, verify_token

ASYNC = pytest.mark.asyncio(loop_scope="session")


def make_token(key, fp="*", days=30, modules=("scripts",), seq=1, nbf=None):
    now = int(time.time())
    c = LicenseClaims(lid=f"00000000-0000-0000-0000-{seq:012d}", seq=seq, customer="T", edition="E", iat=now,
                      nbf=nbf if nbf is not None else now - 10, exp=now + days * 86400, fp=fp, modules=list(modules),
                      limits={"max_users": 2})
    raw = canonical(c.to_payload())
    return join_token(raw, key.sign(raw))


def test_parse_steps_dsl():
    assert heuristic.parse_step('preencher "Valor" com "10,00"') == {"kind": "fill", "args": ["Valor", "10,00"]}
    assert heuristic.parse_step("api GET /x => 200")["kind"] == "api"
    assert heuristic.parse_step("faça algo livre") is None


def test_structure_plan_ignores_requirement_lines_and_links_traceability():
    txt = "RN-1: regra\nSuíte: A\nCT-001 Caso um (RN-1)\n- abrir /a\n- verificar texto \"ok\"\n"
    reqs = heuristic.extract_requirements(txt)
    p = heuristic.structure_plan(txt, reqs)
    assert [r["code"] for r in reqs] == ["RN-1"]
    case = p["suites"][0]["cases"][0]
    assert case["code"] == "CT-001" and case["requirement_codes"] == ["RN-1"] and len(case["steps"]) == 2
    assert p["stats"]["requirements_covered"] == 1


def test_uncovered_requirement_becomes_agent_case():
    p = heuristic.structure_plan("", [{"code": "AC-9", "kind": "acceptance_criterion", "text": "Algo deve acontecer", "story_key": None}])
    c = p["suites"][0]["cases"][0]
    assert c["exec_mode"] == "agent" and c["requirement_codes"] == ["AC-9"]


def test_license_signature_fingerprint_and_expiry():
    k = Ed25519PrivateKey.generate()
    tok = make_token(k, fp="TPA-AAAA-AAAA-AAAA-AAAA")
    with pytest.raises(LicenseError) as e:
        verify_token(tok, k.public_key(), fingerprint="TPA-BBBB-BBBB-BBBB-BBBB")
    assert e.value.code == "wrong_machine"
    assert verify_token(tok, k.public_key(), fingerprint="TPA-AAAA-AAAA-AAAA-AAAA").claims.customer == "T"
    with pytest.raises(LicenseError) as e:
        verify_token(tok, Ed25519PrivateKey.generate().public_key())
    assert e.value.code == "bad_signature"
    with pytest.raises(LicenseError) as e:
        verify_token(make_token(k), k.public_key(), now=time.time() + 31 * 86400)
    assert e.value.code == "expired"


@ASYNC
async def test_license_manager_lock_and_modules(db):
    from testpilot.core.errors import Forbidden, Locked
    from testpilot.licensing.manager import LicenseManager
    k = Ed25519PrivateKey.generate()
    lm = LicenseManager()
    import base64
    from cryptography.hazmat.primitives import serialization
    lm.configure(base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode())
    await lm.refresh()
    with pytest.raises(Locked):
        lm.ensure_active()
    await lm.install(make_token(k, seq=5), None)
    assert lm.status == "active"
    lm.ensure_module("scripts")
    with pytest.raises(Forbidden):
        lm.ensure_module("agents")
    await lm.refresh(now=time.time() + 40 * 86400)   # o tempo passou: trava tudo
    assert lm.status in ("expired", "tampered")
    with pytest.raises(Locked):
        lm.ensure_active()
    from testpilot.core.errors import AppError
    with pytest.raises(AppError):
        await lm.install(make_token(k, seq=3), None)   # chave mais antiga
    await lm.install(make_token(k, seq=6, modules=("scripts", "agents")), None)
    lm.ensure_module("agents")


@ASYNC
async def test_queue_skip_locked_and_env_lock(db):
    from testpilot.core import queue
    from testpilot.db.pool import transaction
    async with transaction() as conn:
        a = await queue.enqueue(conn, kind="case_run", target="runner", requires=["python"], locks=["env:1:write"], payload={})
        b = await queue.enqueue(conn, kind="case_run", target="runner", requires=["python", "browser"], payload={})
    got = await queue.lease(target="runner", worker="W1", capabilities=["python"], limit=5)
    assert [j["id"] for j in got] == [a]            # b exige navegador
    got2 = await queue.lease(target="runner", worker="W2", capabilities=["python", "browser"], limit=5)
    assert [j["id"] for j in got2] == [b]
    await queue.complete(a, ok=True)
    await queue.complete(b, ok=False, error="x")
    from testpilot.db.pool import connection
    async with connection() as conn:
        assert await conn.fetchval("SELECT status FROM run.jobs WHERE id=$1", b) == "ready"   # nova tentativa
        assert await conn.fetchval("SELECT count(*) FROM run.resource_locks") == 0



@ASYNC
async def test_queue_heavy_jobs_do_not_starve_light(db):
    """Com a IA lenta gerando documentos, a leitura de fontes ainda precisa sair (worker reserva por tipo)."""
    from testpilot.core import queue
    from testpilot.db.pool import transaction
    async with transaction() as conn:
        heavy = [await queue.enqueue(conn, kind="generate_docs", payload={"project_id": 1}, priority=90) for _ in range(3)]
        light = await queue.enqueue(conn, kind="ingest_source", payload={"source_id": 1}, priority=10)
    got = await queue.lease(target="server", worker="S", limit=25, project_caps=False, exclude_kinds=["generate_docs"])
    assert light in [j["id"] for j in got] and not any(j["kind"] == "generate_docs" for j in got)
    got = await queue.lease(target="server", worker="S", limit=2, project_caps=False, kinds=["generate_docs"])
    assert len(got) == 2 and all(j["kind"] == "generate_docs" for j in got)
    assert set(heavy) & {j["id"] for j in got}



@ASYNC
async def test_restart_releases_own_orphan_leases(db):
    from testpilot.core import queue
    from testpilot.db.pool import transaction, connection
    async with transaction() as conn:
        j = await queue.enqueue(conn, kind="ingest_source", payload={"source_id": 9}, priority=99)
    got = await queue.lease(target="server", worker="SRV-X", limit=25, project_caps=False, kinds=["ingest_source"])
    assert j in [x["id"] for x in got]
    assert await queue.release_own("SRV-X") >= 1
    async with connection() as conn:
        st, att = await conn.fetchrow("SELECT status, attempts FROM run.jobs WHERE id=$1", j)
    assert st == "ready" and att == 0


def test_every_capability_is_an_mcp_tool():
    from testpilot.core.capability import REGISTRY
    import asyncio as aio
    from testpilot.mcp_server import build_mcp
    tools = {t.name for t in aio.new_event_loop().run_until_complete(build_mcp().list_tools())}
    assert tools == {c.name.replace(".", "_") for c in REGISTRY.values()} and len(tools) >= 80


def test_pii_masking():
    from testpilot.ai.providers import mask_pii
    t = mask_pii("CPF 123.456.789-09, e-mail ana@acme.com, valor R$ 1.250,00")
    assert "123.456" not in t and "ana@" not in t and "1.250" not in t


@ASYNC
async def test_dead_ingest_marks_source_error_and_resend_reprocesses(db, tmp_path, monkeypatch):
    """Leitura que desistiu não deixa a fonte 'pendente' para sempre; enviar de novo lê outra vez."""
    from testpilot.core import queue
    from testpilot.core.capability import Ctx
    from testpilot.db.pool import connection, transaction
    from testpilot.security.auth import SYSTEM
    from testpilot.services import knowledge
    monkeypatch.setattr(knowledge, "_store", lambda pid, fn, data: _fake_store(data))
    async with transaction() as conn:
        pid = await conn.fetchval("INSERT INTO core.projects (key, name, root_subdir) VALUES ('DEAD','Dead','DEAD') RETURNING id")
    ctx = Ctx(principal=SYSTEM)
    r = await knowledge.sources_add_text(ctx, project_id=pid, title="Spec", content="REQ-001: algo")
    async with connection() as conn:
        jid = await conn.fetchval("SELECT id FROM run.jobs WHERE kind='ingest_source' AND (payload->>'source_id')::bigint=$1", r["id"])
        await conn.execute("UPDATE run.jobs SET status='leased', attempts=max_attempts, leased_until=now()-interval '1 s' WHERE id=$1", jid)
    await queue.reclaim_expired()
    async with connection() as conn:
        st, err = await conn.fetchrow("SELECT status, error FROM kb.sources WHERE id=$1", r["id"])
    assert st == "error" and "Envie a fonte de novo" in err
    again = await knowledge.sources_add_text(ctx, project_id=pid, title="Spec", content="REQ-001: algo")
    assert again["id"] == r["id"] and again.get("reprocessing")
    async with connection() as conn:
        assert await conn.fetchval("SELECT status FROM kb.sources WHERE id=$1", r["id"]) == "pending"
        assert await conn.fetchval("SELECT count(*) FROM run.jobs WHERE kind='ingest_source' AND status='ready' "
                                   "AND (payload->>'source_id')::bigint=$1", r["id"]) == 1


async def _fake_store(data):
    import hashlib
    return "mem://x", hashlib.sha256(data).digest()
