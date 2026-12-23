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
    (r"primeiro nome", "primeiro_nome"), (r"sobrenome", "sobrenome"), (r"nome", "nome"),
    (r"cidade|munic[ií]pio", "cidade"), (r"\buf\b|estado", "uf"), (r"logradouro|endere[cç]o|\brua\b", "logradouro"),
    (r"n[uú]mero|^n[ºo°]\b", "numero"), (r"bairro", "bairro"), (r"complemento", "complemento"),
]
FREE_TEXT = re.compile(r"descri|observa|relato|coment|detalhe|motivo|mensagem|hist[oó]rico|justificativa", re.I)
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
