"""O que nunca sai do app para o agente: e-mails, IBAN, números de conta ou cartão e os dados de acesso do cadastro.

Cada um segue como um código, por exemplo [oculto-1]. O agente pode usar o código (filtrar, copiar, escrever num
comentário) sem ver o que está por trás; o MyFinance troca-o de volta antes de executar ou de mostrar.
"""
import re

from db.connection import get_connection

_EMAIL = r'[^\s@<>"\']+@[^\s@<>"\']+\.\w+'
_IBAN = r'\b[A-Za-z]{2}\d{2}(?: ?[A-Za-z0-9]{4}){3,}(?: ?[A-Za-z0-9]{1,4})?\b'
_NUMERO = r'(?<![\w.,])\d(?:[ .\-/]?\d){6,}(?![\d])'
_CODIGO = re.compile(r'\[oculto-(\d+)\]')
# Números compridos que não são contas: datas (com ou sem hora) e quantias.
_NAO_E_CONTA = re.compile(
    r'\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?: \d{1,2})?'
    r'|\d{1,2}[-/.]\d{1,2}[-/.](?:\d{4}|\d{2})(?: \d{1,2})?'
    r'|(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])'
    r'|\d{1,3}(?:[. ]\d{3})+|\d+\.\d+')
_ACESSO = '[dado de acesso]'


def dados_de_acesso(user):
    """Valores do cadastro de contas que não podem sair, os mais compridos primeiro."""
    conn = get_connection()
    try:
        linhas = conn.execute('SELECT agencia, conta, dados_acesso, senha FROM cad_contas WHERE user_email=%s', (user,)).fetchall()
    finally:
        conn.close()
    valores = {str(v).strip() for r in linhas for v in r.values() if v}
    # Curtos demais (uma agência "0001") apareceriam em datas e valores, e sozinhos não identificam a conta.
    return sorted((v for v in valores if len(v) >= 5), key=len, reverse=True)


class Cofre:
    def __init__(self, acesso=(), guardados=()):
        self.acesso = [re.compile(rf'(?<!\w){re.escape(v)}(?!\w)', re.I) for v in acesso]
        self.guardados = list(guardados)

    def _codigo(self, m):
        v = m.group()
        if m.re.pattern == _NUMERO and _NAO_E_CONTA.fullmatch(v):
            return v
        if v not in self.guardados:
            self.guardados.append(v)
        return f'[oculto-{self.guardados.index(v) + 1}]'

    def ocultar(self, v):
        if isinstance(v, dict):
            return {k: self.ocultar(x) for k, x in v.items()}
        if isinstance(v, list):
            return [self.ocultar(x) for x in v]
        if not isinstance(v, str):
            return v
        for padrao in self.acesso:
            v = padrao.sub(_ACESSO, v)
        for padrao in (_EMAIL, _IBAN, _NUMERO):
            v = re.compile(padrao).sub(self._codigo, v)
        return v

    def revelar(self, v):
        if isinstance(v, dict):
            return {k: self.revelar(x) for k, x in v.items()}
        if isinstance(v, list):
            return [self.revelar(x) for x in v]
        if not isinstance(v, str):
            return v
        return _CODIGO.sub(lambda m: self.guardados[int(m[1]) - 1] if 0 < int(m[1]) <= len(self.guardados) else m[0], v)
