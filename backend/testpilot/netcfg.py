"""Rede corporativa: confiança nos certificados do Windows, proxy e diagnóstico de TLS.

Em empresas com inspeção de TLS (Zscaler, Netskope, Palo Alto, Fortinet, Forcepoint, Blue Coat...), o proxy
reassina cada site com a CA da própria empresa. Essa CA é instalada pela TI no repositório do Windows, mas o
Python (certifi/OpenSSL), o Node (Playwright) e o Git (OpenSSL) usam a própria lista de CAs e não a enxergam:
daí o erro "CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate".

apply() faz o Python usar o repositório do sistema (truststore, MIT) e acrescenta, se configurado, um bundle
PEM extra. Também propaga o proxy para httpx/pip/Playwright pelas variáveis padrão.
Este arquivo é idêntico em backend/testpilot/netcfg.py e runner/tprunner/netcfg.py.
"""
from __future__ import annotations

import os
import socket
import ssl
from urllib.parse import urlsplit

_STATE: dict = {"system_trust": False, "ca_bundle": None, "proxy": None, "error": None}
LOCAL = "localhost,127.0.0.1,::1"


def apply(proxy: str | None = None, no_proxy: str | None = None, ca_bundle: str | None = None,
          system_trust: bool | None = None) -> dict:
    """Chamar uma vez, no início do processo, antes de criar clientes HTTP."""
    proxy = proxy or os.environ.get("TP_PROXY") or None
    no_proxy = no_proxy or os.environ.get("TP_NO_PROXY") or None
    ca_bundle = ca_bundle or os.environ.get("TP_CA_BUNDLE") or None
    if system_trust is None:
        system_trust = os.environ.get("TP_SYSTEM_TRUST", "1") not in ("0", "false", "no")

    if proxy:
        for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
            os.environ.setdefault(k, proxy)
        _STATE["proxy"] = _mask_proxy(proxy)
    # o próprio servidor, o runner local e o Ollama nunca passam pelo proxy
    np = ",".join(x for x in (os.environ.get("NO_PROXY"), no_proxy, LOCAL) if x)
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = np

    if ca_bundle and os.path.isfile(ca_bundle):
        _STATE["ca_bundle"] = ca_bundle
        # Node (Playwright ao baixar navegadores) e ferramentas que leem estas variáveis
        os.environ.setdefault("NODE_EXTRA_CA_CERTS", ca_bundle)
        if not system_trust:
            os.environ.setdefault("SSL_CERT_FILE", ca_bundle)
            os.environ.setdefault("REQUESTS_CA_BUNDLE", ca_bundle)
    if system_trust:
        try:
            import truststore
            truststore.inject_into_ssl()
            _STATE["system_trust"] = True
        except Exception as e:  # noqa: BLE001 - sem truststore cai no bundle (se houver) ou no certifi
            _STATE["error"] = f"truststore indisponível: {e}"
            if ca_bundle and os.path.isfile(ca_bundle):
                os.environ.setdefault("SSL_CERT_FILE", ca_bundle)
    if ca_bundle and _STATE["system_trust"]:
        _extend_default_context(ca_bundle)
    os.environ.setdefault("NODE_USE_SYSTEM_CA", "1")   # Node 22.15+/23.8+: usa o repositório do Windows
    return dict(_STATE)


def _extend_default_context(bundle: str) -> None:
    """Com truststore ativo, o bundle extra é somado ao repositório do sistema (não o substitui)."""
    orig = ssl.create_default_context

    def ctx(*a, **kw):
        c = orig(*a, **kw)
        try:
            c.load_verify_locations(cafile=bundle)
        except Exception:  # noqa: BLE001
            pass
        return c
    ssl.create_default_context = ctx  # type: ignore[assignment]


def _mask_proxy(p: str) -> str:
    u = urlsplit(p if "://" in p else f"http://{p}")
    host = u.hostname or ""
    return f"{u.scheme}://{'***@' if u.username else ''}{host}{f':{u.port}' if u.port else ''}"


def state() -> dict:
    return dict(_STATE)


def explain_tls_error(err: BaseException | str) -> str | None:
    """Traduz erros de TLS/proxy para uma orientação de quem administra a rede."""
    t = str(err)
    low = t.lower()
    if "certificate_verify_failed" in low or "unable to get local issuer" in low or "self signed certificate in certificate chain" in low \
            or "self-signed certificate in certificate chain" in low:
        return ("O certificado do site não é reconhecido. Em rede corporativa isso costuma ser a inspeção de TLS do proxy: "
                "a CA da empresa precisa estar no repositório 'Autoridades de Certificação Raiz Confiáveis' do Windows "
                "(o Provixa.IA usa esse repositório) ou ser apontada em Configurações > Rede > Certificados adicionais (.pem).")
    if "certificate has expired" in low or "certificate_expired" in low:
        return "O certificado do site expirou, ou o relógio desta máquina está errado (confira data, hora e fuso)."
    if "hostname mismatch" in low or "doesn't match" in low:
        return "O certificado não corresponde ao endereço: confira a URL ou se o proxy está interceptando um domínio que não deveria."
    if "407" in t or "proxy authentication" in low:
        return ("O proxy pede autenticação. Informe usuário e senha no endereço do proxy (http://usuario:senha@proxy:porta) "
                "ou peça à TI uma exceção de autenticação para este servidor. Proxies só com NTLM/Kerberos exigem um proxy local (ex.: px).")
    if "proxyerror" in low or "proxy" in low and ("connect" in low or "refused" in low):
        return "Não foi possível falar com o proxy configurado: confira endereço e porta em Configurações > Rede."
    if "getaddrinfo failed" in low or "name or service not known" in low or "nodename nor servname" in low:
        return "O nome não foi resolvido (DNS). Em rede corporativa, a saída para a internet pode exigir proxy."
    if "timed out" in low or "timeout" in low:
        return "Tempo esgotado: firewall ou proxy pode estar bloqueando a saída para este endereço."
    if "connection refused" in low or "actively refused" in low:
        return "Conexão recusada: o serviço não está escutando nessa porta ou um firewall bloqueia."
    return None


def probe(url: str, timeout: float = 8.0) -> dict:
    """Diagnóstico de TLS de um endereço: quem assinou o certificado (revela inspeção do proxy),
    validade e se a cadeia é aceita com a configuração atual."""
    u = urlsplit(url if "://" in url else f"https://{url}")
    host, port = u.hostname or "", u.port or (443 if u.scheme == "https" else 80)
    out: dict = {"host": host, "port": port, "dns": None, "tcp": False, "tls": None, "issuer": None, "subject": None,
                 "not_after": None, "intercepted": None, "error": None, "hint": None, "via_proxy": bool(os.environ.get("HTTPS_PROXY"))}
    try:
        out["dns"] = socket.gethostbyname(host)
    except OSError as e:
        out["error"], out["hint"] = str(e), explain_tls_error(e)
        return out
    if u.scheme != "https":
        return out
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw:
            out["tcp"] = True
            # 1) sem validar, só para ler quem assinou (inspeção de TLS aparece aqui)
            nv = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            nv.check_hostname = False
            nv.verify_mode = ssl.CERT_NONE
            with nv.wrap_socket(raw, server_hostname=host) as s:
                der = s.getpeercert(binary_form=True)
                out["tls"] = s.version()
        info = _cert_info(der)
        out.update(info)
        issuer = (info.get("issuer") or "").lower()
        known = ("digicert", "let's encrypt", "lets encrypt", "isrg", "globalsign", "sectigo", "comodo", "google trust",
                 "amazon", "microsoft", "entrust", "godaddy", "go daddy", "baltimore", "usertrust", "certum", "identrust",
                 "cloudflare", "gts ", "thawte", "geotrust", "starfield", "buypass", "ssl.com", "actalis", "harica")
        corp = ("zscaler", "netskope", "palo alto", "fortinet", "fortigate", "forcepoint", "blue coat", "bluecoat", "symantec web",
                "sophos", "checkpoint", "check point", "cisco umbrella", "mcafee web", "proxy", "inspection", "firewall")
        out["intercepted"] = any(c in issuer for c in corp) or (bool(issuer) and not any(k in issuer for k in known))
        # 2) validando com a configuração atual (truststore/bundle)
        with socket.create_connection((host, port), timeout=timeout) as raw2:
            with ssl.create_default_context().wrap_socket(raw2, server_hostname=host):
                out["verified"] = True
    except ssl.SSLError as e:
        out["verified"] = False
        out["error"], out["hint"] = str(e), explain_tls_error(e)
    except OSError as e:
        out["error"], out["hint"] = str(e), explain_tls_error(e)
    return out


def _cert_info(der: bytes) -> dict:
    try:
        from cryptography import x509
        c = x509.load_der_x509_certificate(der)
        def cn(name):
            parts = [a.value for a in name if a.oid._name in ("commonName", "organizationName")]
            return " · ".join(str(p) for p in parts)
        return {"issuer": cn(c.issuer), "subject": cn(c.subject),
                "not_after": c.not_valid_after_utc.isoformat() if hasattr(c, "not_valid_after_utc") else str(c.not_valid_after)}
    except Exception:  # noqa: BLE001
        return {}
