"""Triagem: textos esperados diferentes não podem cair na mesma assinatura; falha de segurança é 'product'."""
from testpilot.services.triage import classify, normalize, signature_of


def test_quoted_expectations_keep_distinct_signatures():
    a = 'Texto esperado não encontrado: "202412-003"'
    b = 'Texto esperado não encontrado: "202408-006"'
    assert normalize(a) != normalize(b)
    assert signature_of(a, "verificar texto")[0] != signature_of(b, "verificar texto")[0]


def test_numbers_outside_quotes_still_normalized():
    assert normalize("Timeout 15000ms excedido") == normalize("Timeout 30000ms excedido")


def test_security_failures_are_product_defects():
    assert classify("Página abriu sem login (OWASP A01 controle de acesso)") == "product"
    assert classify("XSS armazenado executou script") == "product"
    assert classify("Exceção JavaScript não tratada na página durante o passo: insertBefore") == "product"
