"""Dados de teste realistas e válidos (Brasil) para massa de validação humana.

Documentos com dígito verificador correto (CPF, CNPJ, RENAVAM), placa Mercosul, chassi (VIN), CEP, telefone,
e-mail em domínio reservado para testes (example.com, RFC 2606), datas e valores coerentes. Os números são gerados ao
acaso: não pertencem a pessoas reais de propósito, mas podem coincidir — por isso a massa só roda em ambiente não
produtivo e os textos livres levam a marca [MASSA PROVIXA] para a pessoa que valida identificar o que é teste.
"""
from __future__ import annotations

import random
import re
import unicodedata
from datetime import date, timedelta

MARK = "[MASSA PROVIXA]"
FIRST = ["Ana", "Bruno", "Carla", "Diego", "Eduarda", "Felipe", "Gabriela", "Henrique", "Isabela", "João", "Larissa", "Marcos",
         "Natália", "Otávio", "Patrícia", "Rafael", "Sabrina", "Thiago", "Vanessa", "William"]
LAST = ["Almeida", "Barbosa", "Cardoso", "Dias", "Esteves", "Ferreira", "Gomes", "Lima", "Martins", "Nogueira", "Oliveira",
        "Pereira", "Ribeiro", "Santos", "Teixeira", "Vieira"]
CITIES = [("São Paulo", "SP", "01310-100", "Avenida Paulista"), ("Rio de Janeiro", "RJ", "20040-020", "Rua da Assembleia"),
          ("Belo Horizonte", "MG", "30130-010", "Avenida Afonso Pena"), ("Curitiba", "PR", "80020-000", "Rua XV de Novembro"),
          ("Porto Alegre", "RS", "90010-150", "Rua dos Andradas"), ("Salvador", "BA", "40020-000", "Avenida Sete de Setembro"),
          ("Recife", "PE", "50010-000", "Rua do Bom Jesus"), ("Goiânia", "GO", "74003-010", "Avenida Goiás")]
BRANDS = [("Volkswagen", "Gol"), ("Fiat", "Argo"), ("Chevrolet", "Onix"), ("Toyota", "Corolla"), ("Hyundai", "HB20"),
          ("Renault", "Kwid"), ("Honda", "Civic"), ("Jeep", "Compass")]
EVENTS = ["Colisão traseira em semáforo", "Colisão lateral em cruzamento", "Batida em estacionamento", "Avaria por granizo",
          "Quebra de para-brisa", "Colisão com animal na rodovia"]


def _dv11(nums: list[int], weights: list[int]) -> int:
    r = sum(n * w for n, w in zip(nums, weights)) % 11
    return 0 if r < 2 else 11 - r


def cpf(rng: random.Random, masked: bool = True) -> str:
    n = [rng.randint(0, 9) for _ in range(9)]
    if len(set(n)) == 1:
        n[0] = (n[0] + 1) % 10
    n.append(_dv11(n, list(range(10, 1, -1))))
    n.append(_dv11(n, list(range(11, 1, -1))))
    s = "".join(map(str, n))
    return f"{s[:3]}.{s[3:6]}.{s[6:9]}-{s[9:]}" if masked else s


def cnpj(rng: random.Random, masked: bool = True) -> str:
    n = [rng.randint(0, 9) for _ in range(8)] + [0, 0, 0, 1]
    n.append(_dv11(n, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]))
    n.append(_dv11(n, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]))
    s = "".join(map(str, n))
    return f"{s[:2]}.{s[2:5]}.{s[5:8]}/{s[8:12]}-{s[12:]}" if masked else s


def renavam(rng: random.Random) -> str:
    n = [rng.randint(0, 9) for _ in range(10)]
    total = sum(d * w for d, w in zip(reversed(n), [2, 3, 4, 5, 6, 7, 8, 9, 2, 3]))
    dv = (total * 10) % 11
    return "".join(map(str, n)) + str(0 if dv == 10 else dv)


def placa(rng: random.Random) -> str:
    L = "ABCDEFGHJKLMNPRSTUVWXYZ"
    return f"{rng.choice(L)}{rng.choice(L)}{rng.choice(L)}{rng.randint(0, 9)}{rng.choice(L)}{rng.randint(0, 9)}{rng.randint(0, 9)}"


def chassi(rng: random.Random) -> str:
    chars = "ABCDEFGHJKLMNPRSTUVWXYZ0123456789"      # VIN não usa I, O, Q
    return "9BW" + "".join(rng.choice(chars) for _ in range(14))


def telefone(rng: random.Random) -> str:
    ddd = rng.choice([11, 21, 31, 41, 51, 61, 71, 81])
    return f"({ddd}) 9{rng.randint(6000, 9999)}-{rng.randint(1000, 9999)}"


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def person(rng: random.Random, i: int) -> dict:
    first, last1, last2 = rng.choice(FIRST), rng.choice(LAST), rng.choice(LAST)
    city, uf, cep, street = rng.choice(CITIES)
    birth = date(1960, 1, 1) + timedelta(days=rng.randint(0, 365 * 40))
    return {"nome": f"{first} {last1} {last2}", "primeiro_nome": first, "sobrenome": f"{last1} {last2}",
            "email": f"{_ascii(first)}.{_ascii(last1)}.teste{i}@example.com", "cpf": cpf(rng), "cnpj": cnpj(rng),
            "telefone": telefone(rng), "nascimento": birth.strftime("%d/%m/%Y"), "cidade": city, "uf": uf, "cep": cep,
            "logradouro": street, "numero": str(rng.randint(10, 2500)), "bairro": "Centro", "complemento": f"Sala {rng.randint(1, 90)}",
            "placa": placa(rng), "renavam": renavam(rng), "chassi": chassi(rng), "marca": BRANDS[i % len(BRANDS)][0],
            "modelo": BRANDS[i % len(BRANDS)][1], "ano": str(rng.randint(2015, 2025)),
            "data_ocorrido": (date.today() - timedelta(days=rng.randint(1, 20))).strftime("%d/%m/%Y"),
            "hora": f"{rng.randint(7, 21):02d}:{rng.choice(['00', '15', '30', '45'])}",
            "datahora": (date.today() - timedelta(days=rng.randint(1, 20))).strftime("%Y-%m-%d") + f"T{rng.randint(7, 21):02d}:{rng.choice(['00', '15', '30', '45'])}",
            "valor": f"{rng.randint(800, 18000):,}".replace(",", ".") + "," + f"{rng.randint(0, 99):02d}",
            "evento": rng.choice(EVENTS), "km": str(rng.randint(5000, 140000))}


# rótulo do campo → chave do registro (primeira que casar vence; ordem importa)
FIELD_RULES = [
    (r"\bcnpj\b", "cnpj"), (r"\bcpf\b|documento do (segurado|condutor|titular)", "cpf"), (r"e-?mail", "email"),
    (r"telefone|celular|whats|contato", "telefone"), (r"nascimento", "nascimento"), (r"\bcep\b", "cep"),
    (r"\bplaca\b", "placa"), (r"renavam", "renavam"), (r"chassi|\bvin\b", "chassi"),
    (r"data (do|da|de) (ocorr|sinistro|evento|acidente)|data do fato|^data$", "data_ocorrido"), (r"\bhora", "hora"),
    (r"valor|preço|preco|or[cç]amento|franquia", "valor"), (r"quilometr|\bkm\b", "km"),
    (r"\bmarca\b|fabricante", "marca"), (r"\bmodelo\b", "modelo"), (r"\bano\b", "ano"),
    (r"primeiro nome", "primeiro_nome"), (r"sobrenome", "sobrenome"), (r"nome|titular|segurad[oa]|condutor|comunicante|respons[aá]vel", "nome"),
    (r"cidade|munic[ií]pio", "cidade"), (r"\buf\b|estado", "uf"), (r"logradouro|endere[cç]o|\brua\b", "logradouro"),
    (r"n[uú]mero|^n[ºo°]\b", "numero"), (r"bairro", "bairro"), (r"complemento", "complemento"),
]
FREE_TEXT = re.compile(r"descri|observa|relato|coment|detalhe|motivo|mensagem|hist[oó]rico|justificativa|message|comment|notes?\b|ticket input", re.I)
NEVER = re.compile(r"senha|password|token|c[oó]digo de verifica|otp|captcha|usu[aá]rio|login", re.I)


def value_for(label: str, original: str, rec: dict, i: int) -> str | None:
    """Novo valor para o campo, ou None para manter o valor do caso aprovado (campo não reconhecido, credencial...)."""
    if "{{" in (original or "") or NEVER.search(label):
        return None
    low = label.lower()
    if FREE_TEXT.search(low):
        return f"{MARK} {rec['evento']} — registro {i + 1} para validação humana."
    for rx, key in FIELD_RULES:
        if re.search(rx, low):
            v = rec[key]
            # mantém o formato do valor aprovado (com ou sem máscara)
            if key in ("cpf", "cnpj", "cep", "telefone") and original and not re.search(r"\D", original):
                v = re.sub(r"\D", "", v)
            return v
    return None


def records(n: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    return [person(rng, i) for i in range(n)]


# ---------------- massa para o plano (quando o usuário não informou valores) ----------------
# Campo sem valor no passo: preencher "CPF" · preencher "CPF" com "" · com "{{massa}}" / "{{gerar}}" / "<cpf>" / "?" / "..."
PLACEHOLDER = re.compile(r"^\s*(\?|\.{3}|x{3,}|<[^>]*>|\{\{\s*(massa|gerar|auto|dado)(\.[\w-]+)?\s*\}\})?\s*$", re.I)
FILL_RX = re.compile(r'^(preencher\s+"([^"]+)")(?:\s+com\s+"([^"]*)")?\s*$', re.I)
FTYPE_KEY = {"cpf": "cpf", "cnpj": "cnpj", "email": "email", "e-mail": "email", "telefone": "telefone", "phone": "telefone",
             "cep": "cep", "date": "data_ocorrido", "data": "data_ocorrido", "money": "valor", "valor": "valor", "plate": "placa",
             "placa": "placa", "number": "numero", "numero": "numero", "text": None}


# ids e nomes técnicos (inglês, camelCase, kebab) que aparecem nos seletores explícitos: #full-name-found, #phoneFound, #data-hora
ID_RULES = [
    (r"data ?hora|date ?time|datetime", "datahora"), (r"\bzip\b|postal", "cep"), (r"\bplate\b|license plate", "placa"),
    (r"phone|fone|\btel\b|mobile|whats", "telefone"), (r"\bmail\b|email", "email"), (r"birth", "nascimento"),
    (r"\b(full )?name\b|\bnome\b", "nome"), (r"\bdate\b|\bdata\b", "data_ocorrido"), (r"\bcity\b", "cidade"),
    (r"\bstreet\b|address", "logradouro"), (r"amount|price|\bvalue\b", "valor"),
]


def key_for(label: str, ftype: str | None = None) -> str | None:
    """Tipo de dado do campo pelo contrato (ftype) ou pelo rótulo; "texto" para campo livre; None para credencial."""
    if NEVER.search(label or ""):
        return None
    if ftype and (ftype or "").lower() in FTYPE_KEY and FTYPE_KEY[ftype.lower()]:
        return FTYPE_KEY[ftype.lower()]
    low = (label or "").lower().lstrip("#").replace("-", " ").replace("_", " ")
    low = re.sub(r"([a-z])([A-Z])", r"\1 \2", (label or "").lstrip("#")).lower().replace("-", " ").replace("_", " ") if label else low
    if FREE_TEXT.search(low):
        return "texto"
    for rx, key in ID_RULES + FIELD_RULES:
        if re.search(rx, low):
            return key
    return "texto"


def _future(days: int) -> str:
    return (date.today() + timedelta(days=days)).strftime("%d/%m/%Y")


INVALID: dict[str, list[tuple[str, str]]] = {
    "cpf": [("111.111.111-11", "dígitos todos iguais"), ("123.456.789-00", "dígito verificador errado"), ("123.456", "incompleto")],
    "cnpj": [("11.111.111/1111-11", "dígitos todos iguais"), ("12.345.678/0001-00", "dígito verificador errado")],
    "email": [("nao-e-um-email", "sem @ e domínio"), ("teste@", "sem domínio"), ("a b@example.com", "com espaço")],
    "telefone": [("(11) 1234", "incompleto"), ("abcdefghijk", "letras")],
    "cep": [("00000-000", "CEP inexistente"), ("123", "incompleto")],
    "placa": [("AAA1A1", "curta"), ("1AA1A11", "começa com número"), ("AAA-1A11", "formato misturado")],
    "renavam": [("12345678900", "dígito verificador errado"), ("123", "incompleto")],
    "chassi": [("123", "incompleto"), ("9BWZZZ377VT00426I", "contém I, que não existe em chassi")],
    "data_ocorrido": [("__FUTURO__", "data futura"), ("31/02/2024", "data inexistente"), ("2024-13-01", "formato e mês inválidos")],
    "nascimento": [("__FUTURO__", "data futura"), ("01/01/1800", "idade impossível")],
    "hora": [("25:00", "hora inexistente"), ("12:60", "minuto inexistente")],
    "datahora": [("__FUTURO_ISO__", "data e hora futuras"), ("2024-02-31T10:00", "data inexistente")],
    "valor": [("-10,00", "negativo"), ("abc", "não numérico"), ("0,00", "zero")],
    "km": [("-1", "negativo"), ("abc", "não numérico")],
    "ano": [("1800", "fora da faixa"), (str(date.today().year + 2), "ano futuro")],
    "numero": [("abc", "não numérico")],
    "nome": [("", "vazio (obrigatório)"), ("A", "curto demais"), ("Nome123", "com números")],
    "texto": [("", "vazio (obrigatório)"), ("<b>teste</b>", "HTML no texto (deve ser exibido como texto)")],
}


def _valid(key: str, rec: dict, label: str, i: int) -> str:
    if key == "texto":
        return f"{MARK} {label.lstrip('#').strip()} — teste {i + 1}"[:120]
    return rec.get(key) or f"{MARK} {label} {i + 1}"


def variations(label: str, ftype: str | None = None, required: bool = False, rule: str | None = None, seed: int = 1) -> dict:
    """Massa por campo, pela técnica de partição de equivalência e valor-limite: válidos, limites e inválidos (com o motivo)."""
    key = key_for(label, ftype)
    if key is None:
        return {"field": label, "type": "credencial", "valid": ["{{usuario}} / {{senha}} do cofre"], "boundary": [], "invalid": []}
    rng = random.Random(seed)
    recs = [person(rng, i) for i in range(3)]
    valid = [_valid(key, r, label, i) for i, r in enumerate(recs)]
    fut_iso = (date.today() + timedelta(days=5)).strftime("%Y-%m-%d") + "T10:00"
    inv = [{"value": _future(5) if v == "__FUTURO__" else fut_iso if v == "__FUTURO_ISO__" else v, "why": w}
           for v, w in INVALID.get(key, INVALID["texto"])]
    if required and not any(x["value"] == "" for x in inv):
        inv.insert(0, {"value": "", "why": "vazio (obrigatório)"})
    boundary = []
    m = re.search(r"(?:m[aá]x(?:imo)?|at[eé])\s*(\d{1,4})\s*(?:caracteres|chars|d[ií]gitos)?", rule or "", re.I)
    if m:
        n = int(m.group(1))
        boundary = [{"value": "A" * n, "why": f"exatamente {n} (limite)"}, {"value": "A" * (n + 1), "why": f"{n + 1} (acima do limite)"}]
    if key == "datahora":
        boundary.append({"value": date.today().strftime("%Y-%m-%d") + "T00:00", "why": "hoje, início do dia (limite da data não futura)"})
    if key in ("data_ocorrido",):
        boundary.append({"value": date.today().strftime("%d/%m/%Y"), "why": "hoje (limite da regra de data não futura)"})
    return {"field": label, "type": key, "required": required, "rule": rule, "valid": valid, "boundary": boundary, "invalid": inv}


def fill_plan(structured: dict, contracts: list[dict] | None = None, seed: int = 1) -> dict:
    """Completa os passos sem valor com massa gerada, de acordo com o que cada caso testa: caso positivo recebe valor
    válido e coerente entre si (mesma pessoa, mesmo veículo); caso negativo que fala do campo recebe um valor inválido.
    Valores escritos pelo usuário e credenciais nunca são trocados. Devolve a massa por campo para revisão."""
    cmap = {(c.get("field") or "").lower(): c for c in (contracts or [])}
    fields: dict[str, dict] = {}
    filled = 0
    n = 0
    for s in structured.get("suites") or []:
        for c in s.get("cases") or []:
            n += 1
            rng = random.Random(seed * 1000 + n)
            rec = person(rng, n)
            negative = "negative" in (c.get("kinds") or []) or bool(re.search(r"inv[aá]lid|incorret|errad|vazio|sem preencher|n[aã]o aceita",
                                                                            c.get("title") or "", re.I))
            used: dict[str, str] = {}
            neg_done = False
            steps = c.get("steps") or []
            for st in steps:
                action = st["action"] if isinstance(st, dict) else str(st)
                m = FILL_RX.match(action.strip())
                if not m or not PLACEHOLDER.match(m.group(3) or ""):
                    continue
                label = m.group(2)
                ct = cmap.get(label.lower().lstrip("#")) or cmap.get(label.lower()) or {}
                key = key_for(label, ct.get("ftype"))
                if key is None:
                    continue
                low = (c.get("title") or "").lower()
                mentions = label.lower().lstrip("#") in low or (key != "texto" and key.split("_")[0] in low)
                if negative and not neg_done and (mentions or len([1 for x in steps if FILL_RX.match(str(x.get("action") if isinstance(x, dict) else x))]) == 1):
                    inv = variations(label, ct.get("ftype"), bool(ct.get("required")), ct.get("rule"), seed + n)["invalid"]
                    value, why = (inv[0]["value"], inv[0]["why"]) if inv else ("", "vazio")
                    used[label] = f"{value} (inválido: {why})"
                    neg_done = True
                else:
                    value = _valid(key, rec, label, n)
                    used[label] = value
                new = f'{m.group(1)} com "{value}"'
                if isinstance(st, dict):
                    st["action"] = new
                    st["parsed"] = {"kind": "fill", "args": [label, value]}
                else:
                    steps[steps.index(st)] = new
                filled += 1
                if label not in fields:
                    fields[label] = variations(label, ct.get("ftype"), bool(ct.get("required")), ct.get("rule"), seed + len(fields))
            if used:
                td = dict(c.get("test_data") or {})
                td["massa"] = {"origem": "gerada pelo Provixa.IA (o plano não trazia valores para estes campos)", "campos": used}
                c["test_data"] = td
    for ct in contracts or []:          # campos obrigatórios conhecidos entram na massa mesmo sem passo que os use
        if ct.get("required") and ct.get("field") and ct["field"] not in fields and key_for(ct["field"], ct.get("ftype")):
            fields[ct["field"]] = variations(ct["field"], ct.get("ftype"), True, ct.get("rule"), seed + len(fields))
    return {"filled_steps": filled, "fields": list(fields.values())}
