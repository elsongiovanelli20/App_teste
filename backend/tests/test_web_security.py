"""Testes das proteções da versão 1.2: escopo por projeto, MFA (obrigatório, anti-replay, troca de aparelho),
setup só local, limite de tentativas, webhooks assinados, cabeçalhos de segurança e validações do Git.

Roda depois de test_units (ordem alfabética), que deixa a licença de sequência 6 instalada."""
import base64
import os
import time

import pyotp
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

os.environ.setdefault("TP_JWT_SECRET", "teste-" + "x" * 40)

from testpilot.core.errors import AppError, Forbidden  # noqa: E402
from testpilot.licensing.format import LicenseClaims, MODULES, canonical, join_token  # noqa: E402
from testpilot.security.auth import password_problems, totp_step  # noqa: E402
from testpilot.security.ratelimit import RateLimiter, TooManyRequests  # noqa: E402
from testpilot.services.repo_analysis import validate_branch, validate_repo_url  # noqa: E402

ASYNC = pytest.mark.asyncio(loop_scope="session")
PW = "Correta-Cavalo-Bateria-42"


# ---------------- unidades ----------------
def test_totp_step_accepts_window_and_rejects_garbage():
    secret = pyotp.random_base32()
    now = time.time()
    code = pyotp.TOTP(secret).at(now)
    step = totp_step(secret, code, now=now)
    assert step == int(now // 30)
    assert totp_step(secret, pyotp.TOTP(secret).at(now - 30), now=now) == step - 1   # relógio levemente atrasado
    assert totp_step(secret, pyotp.TOTP(secret).at(now - 120), now=now) is None      # código velho
    assert totp_step(secret, "12345", now=now) is None
    assert totp_step(secret, "", now=now) is None


def test_password_policy():
    assert password_problems("curta1") != []
    assert password_problems("senha1234567") != []                        # senha comum
    assert password_problems("aaaaaaaaaaa1") != []                        # repetitiva
    assert password_problems("Maria-Souza-2026x", name="Maria Souza") != []   # contém o nome
    assert password_problems(PW, email="ana@empresa.com", name="Ana Lima") == []


def test_rate_limiter_window():
    rl = RateLimiter(limit=3, window_s=10)
    for t in (0, 1, 2):
        rl.hit("ip", now=t)
    with pytest.raises(TooManyRequests):
        rl.hit("ip", now=3)
    rl.hit("ip", now=10.5)            # a primeira saiu da janela
    rl.hit("outro-ip", now=3)         # chaves independentes


@pytest.mark.parametrize("url", ["--upload-pack=calc.exe", "-c core.sshCommand=x", "ext::sh -c touch% /tmp/x",
                                 "fd::17", "http://git.local/app.git", "https://x/\nrepo"])
def test_repo_url_rejects_dangerous(url):
    with pytest.raises(AppError):
        validate_repo_url(url)


def test_repo_url_and_branch_accept_normal():
    for u in ("https://github.com/org/app.git", "git@github.com:org/app.git", "ssh://git@host/org/app.git", r"D:\repos\app"):
        assert validate_repo_url(u) == u
    assert validate_branch("feature/JIRA-12_novo") == "feature/JIRA-12_novo"
    assert validate_branch("") == ""          # vazio = branch padrão do repositório (o clone não recebe --branch)
    for b in ("--upload-pack=x", "a..b", "x y", "-b"):
        with pytest.raises(AppError):
            validate_branch(b)


def test_network_policy():
    from testpilot.services.identity import _ip_allowed
    pol = {"allowed_cidrs": ["10.0.0.0/8"]}
    assert _ip_allowed(pol, "10.1.2.3")
    assert not _ip_allowed(pol, "192.168.0.10")
    assert _ip_allowed(pol, "127.0.0.1")           # console local nunca é trancado
    assert _ip_allowed({}, "8.8.8.8")


# ---------------- integração HTTP ----------------
def _token(key, seq):
    now = int(time.time())
    c = LicenseClaims(lid=f"00000000-0000-0000-0000-{seq:012d}", seq=seq, customer="Seg", edition="E", iat=now, nbf=now - 10,
                      exp=now + 90 * 86400, fp="*", modules=list(MODULES), limits={"max_users": 10, "max_projects": 10})
    raw = canonical(c.to_payload())
    return join_token(raw, key.sign(raw))


@pytest.fixture(scope="module")
def app_env():
    from testpilot.app import create_app
    from testpilot.licensing.manager import license_manager
    key = Ed25519PrivateKey.generate()
    license_manager.configure(base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw,
                                                                             serialization.PublicFormat.Raw)).decode())
    return create_app(start_background=False), key


def _client(app, ip="127.0.0.1"):
    import httpx
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(ip, 5555)), base_url="http://provixa.test")


async def _login(c, email, pw=PW):
    r = await c.post("/api/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return r.json()


def _auth(tok):
    return {"Authorization": f"Bearer {tok}"}


@ASYNC
async def test_end_to_end_security(db, app_env):
    from testpilot.db.pool import connection
    from testpilot.licensing.manager import license_manager
    app, key = app_env
    async with connection() as conn:
        assert not await conn.fetchval("SELECT count(*) FROM sec.users"), "esperava banco sem usuários"
        await conn.execute("UPDATE core.settings SET value = value || '{\"mfa_required\": false}' WHERE key='security'")
    await license_manager.install(_token(key, 100), None)
    assert license_manager.status == "active"

    async with _client(app) as c, _client(app, ip="10.20.30.40") as remote:
        # cabeçalhos de segurança e documentação da API desligada fora do modo desenvolvimento
        h = await c.get("/api/health")
        assert "frame-ancestors 'none'" in h.headers["content-security-policy"]
        assert h.headers["cache-control"] == "no-store"
        assert (await c.get("/api/openapi.json")).status_code == 404

        # setup só a partir do próprio servidor
        r = await remote.post("/api/setup/admin", json={"email": "intruso@x.com", "password": PW})
        assert r.status_code == 403 and r.json()["error"] == "setup_local_only"
        r = await c.post("/api/setup/admin", json={"email": "admin@empresa.com", "password": PW, "name": "Ana Admin"})
        assert r.status_code == 200, r.text
        r = await c.post("/api/setup/admin", json={"email": "segundo@empresa.com", "password": PW})
        assert r.status_code == 409

        adm = (await _login(c, "admin@empresa.com"))["access_token"]
        A = _auth(adm)
        cap = lambda cap_name_, tok=A, **kw: c.post(f"/api/cap/{cap_name_}", json=kw, headers=tok)  # noqa: E731

        # último administrador não pode se desativar nem perder o perfil
        me_id = await _uid("admin@empresa.com")
        assert (await cap("users.set_status", user_id=me_id, status="disabled")).json()["error"] == "self_disable"
        assert (await cap("users.set_roles", user_id=me_id, roles=["viewer"])).json()["error"] == "last_admin"

        # ---------- escopo por projeto ----------
        async with connection() as conn:
            pa = await conn.fetchval("INSERT INTO core.projects (key, name, root_subdir) VALUES ('PA','Projeto A','PA') RETURNING id")
            pb = await conn.fetchval("INSERT INTO core.projects (key, name, root_subdir) VALUES ('PB','Projeto B','PB') RETURNING id")
            plan_b = await conn.fetchval("INSERT INTO plan.plans (project_id, name) VALUES ($1,'Plano B') RETURNING id", pb)
        r = await cap("users.create", email="ana@empresa.com", display_name="Ana Analista", roles=["analyst"], password=PW)
        assert r.status_code == 200, r.text
        ana = r.json()["id"]
        assert (await cap("users.set_roles", user_id=ana, roles=["analyst"], project_id=pa)).status_code == 200
        assert (await cap("users.set_roles", user_id=ana, roles=[], project_id=None)).status_code == 200
        B = _auth((await _login(c, "ana@empresa.com"))["access_token"])
        ps = (await cap("projects.list", B)).json()
        assert [p["key"] for p in ps] == ["PA"]
        r = await cap("projects.get", B, project_id=pb)
        assert r.status_code == 403
        r = await cap("plans.get", B, plan_id=plan_b)                 # ID de recurso de outro projeto
        assert r.status_code == 403 and r.json()["error"] == "project_denied"
        r = await cap("plans.update", B, plan_id=plan_b, name="hackeado")
        assert r.status_code == 403
        async with connection() as conn:
            assert await conn.fetchval("SELECT name FROM plan.plans WHERE id=$1", plan_b) == "Plano B"
        r = await cap("knowledge.summary", B)                         # sem project_id: assume o único projeto dela
        assert r.status_code == 200, r.text

        # ---------- MFA: ativação, troca de aparelho exige código atual, anti-replay ----------
        s1 = (await cap("auth.mfa_setup")).json()["secret"]
        r = await cap("auth.mfa_enable", code=pyotp.TOTP(s1).now())
        assert r.status_code == 200 and r.json()["access_token"]
        A = _auth(r.json()["access_token"])
        r = await c.post("/api/cap/auth.mfa_setup", json={}, headers=A)   # sessão roubada não desliga o MFA
        assert r.status_code == 403 and r.json()["error"] == "current_mfa_required"
        async with connection() as conn:
            assert await conn.fetchval("SELECT mfa_enabled FROM sec.users WHERE id=$1", me_id)

        lg = await _login(c, "admin@empresa.com")
        assert lg["mfa_required"]
        assert (await c.get("/api/cap", headers=_auth(lg["access_token"]))).status_code == 401
        code = pyotp.TOTP(s1).now()
        async with connection() as conn:     # o código usado na ativação valeria de novo na mesma janela: libera o passo anterior
            await conn.execute("UPDATE sec.users SET mfa_last_step = mfa_last_step - 1 WHERE id=$1", me_id)
        r = await c.post("/api/auth/mfa", json={"code": code}, headers=_auth(lg["access_token"]))
        assert r.status_code == 200, r.text
        lg2 = await _login(c, "admin@empresa.com")
        r = await c.post("/api/auth/mfa", json={"code": code}, headers=_auth(lg2["access_token"]))
        assert r.status_code == 401 and r.json()["error"] == "invalid_mfa"      # mesmo código não serve duas vezes
        for _ in range(4):
            r = await c.post("/api/auth/mfa", json={"code": "000000"}, headers=_auth(lg2["access_token"]))
        assert r.json()["error"] == "mfa_locked"                                # 5 erros encerram a sessão

        # ---------- política de MFA obrigatório: usuária sem MFA só pode configurá-lo ----------
        async with connection() as conn:
            await conn.execute("UPDATE core.settings SET value = value || '{\"mfa_required\": true}' WHERE key='security'")
        B = _auth((await _login(c, "ana@empresa.com"))["access_token"])
        me = (await cap("auth.me", B)).json()
        assert me["mfa_enroll_required"] is True
        r = await cap("projects.list", B)
        assert r.status_code == 401 and r.json()["error"] == "mfa_setup_required"
        assert (await cap("auth.mfa_setup", B)).status_code == 200
        async with connection() as conn:
            await conn.execute("UPDATE core.settings SET value = value || '{\"mfa_required\": false}' WHERE key='security'")

        # ---------- webhook sem segredo é recusado; resposta igual para projeto inexistente ----------
        r = await c.post("/api/hooks/git/PA", json={"ref": "refs/heads/main"})
        assert r.status_code == 401 and r.json()["error"] == "webhook_not_configured"
        r2 = await c.post("/api/hooks/git/NAOEXISTE", json={})
        assert r2.status_code == 401 and r2.json()["error"] == r.json()["error"]

        # ---------- runner só mexe no que reservou ----------
        async with connection() as conn:
            from testpilot.security.auth import sha256
            await conn.execute("INSERT INTO run.machines (code, hostname, token_hash) VALUES ('M1','m1',$1)", sha256("tpm_teste"))
        r = await c.post("/api/runner/jobs/999999/done", json={"ok": True}, headers={"X-Runner-Token": "tpm_teste"})
        assert r.status_code == 403
        r = await c.get("/api/runner/artifact/1.zip", headers={"X-Runner-Token": "tpm_teste"})
        assert r.status_code == 403

        # ---------- limite de tentativas de login por IP ----------
        async with _client(app, ip="10.66.66.66") as bad:
            codes = [(await bad.post("/api/auth/login", json={"email": f"x{i}@y.com", "password": "errada"})).status_code for i in range(12)]
        assert codes[0] == 401 and codes[-1] == 429


async def _uid(email):
    from testpilot.db.pool import connection
    async with connection() as conn:
        return await conn.fetchval("SELECT id FROM sec.users WHERE email=$1", email)


@ASYNC
async def test_scope_requires_project_when_many(db):
    """Usuário com acesso a 2+ projetos precisa dizer qual (não recebe dados de todos)."""
    from testpilot.core.capability import REGISTRY, Ctx, _enforce_scope
    from testpilot.security.auth import Principal
    p = Principal(kind="user", user_id=1, display="t", permissions=frozenset({"projects.read"}), project_scope=frozenset({1, 2}))
    with pytest.raises(Forbidden):
        await _enforce_scope(REGISTRY["gates.list"], Ctx(principal=p), {})
    kw = {}
    one = Principal(kind="user", user_id=1, display="t", permissions=frozenset(), project_scope=frozenset({7}))
    await _enforce_scope(REGISTRY["gates.list"], Ctx(principal=one), kw)
    assert kw["project_id"] == 7


@ASYNC
async def test_runner_ownership_allows_own_leased_job(db):
    from testpilot.app import _runner_owns
    from testpilot.core import queue
    from testpilot.db.pool import transaction
    async with transaction() as conn:
        jid = await queue.enqueue(conn, kind="case_run", target="runner", payload={"case_run_id": 424242, "artifact_id": 77})
    got = await queue.lease(target="runner", worker="M-DONO", capabilities=[], limit=5)
    assert jid in [j["id"] for j in got]
    dono, outro = {"code": "M-DONO"}, {"code": "M-OUTRO"}
    assert await _runner_owns(dono, "case_run_id", 424242)
    assert await _runner_owns(dono, "artifact_id", 77)
    assert not await _runner_owns(outro, "case_run_id", 424242)
    assert not await _runner_owns(dono, "case_run_id", 1)
    await queue.complete(jid, ok=True)
    assert not await _runner_owns(dono, "case_run_id", 424242)     # terminou: perde o acesso


# ---------------- 1.2.1: configuração dos agentes ----------------
def test_agents_setting_validation():
    from testpilot.services.admin import _validate_agents
    assert _validate_agents({"engine": "picoclaw", "max_minutes": "30", "approval_for": "liquidar, estornar ,"}) == \
        {"engine": "picoclaw", "max_minutes": 30, "approval_for": ["liquidar", "estornar"]}
    for bad in ({"engine": "shell"}, {"max_minutes": 0}, {"max_minutes": 9999}, {"max_actions_total": "x"}, {"approval_for": list("a" * 51)}):
        with pytest.raises(AppError):
            _validate_agents(bad)
    assert _validate_agents({"desconhecida": 1}) == {}        # chaves fora da lista são descartadas


@ASYNC
async def test_agents_setting_seeded(db):
    from testpilot.db.pool import connection
    async with connection() as conn:
        v = await conn.fetchval("SELECT value FROM core.settings WHERE key='agents'")
    assert v["engine"] == "auto" and v["max_minutes"] == 45     # 0019: o app decide o motor por caso


def test_markdown_to_docx_renders_tables_and_lists():
    from testpilot.services.docs_gen import markdown_to_docx
    import io, docx
    data = markdown_to_docx("# PDD\n\n## Regras\n\n| Código | Regra |\n|---|---|\n| RN-01 | Placa \\| Mercosul |\n\n- item **um**\n1. passo\n\n```mermaid\nflowchart LR\nA-->B\n```\n")
    d = docx.Document(io.BytesIO(data))
    assert d.tables and d.tables[0].rows[1].cells[1].text == "Placa | Mercosul"
    assert any("item um" in p.text for p in d.paragraphs)
