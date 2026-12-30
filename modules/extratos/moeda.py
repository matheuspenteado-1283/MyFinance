"""Identificação da moeda de um lançamento e do seu equivalente em EUR.

Ordem: o próprio lançamento, o extrato e a conta bancária escolhida. Sem resposta, a moeda
fica None e a tela pergunta ao usuário. Nenhuma moeda e nenhum câmbio são presumidos.
"""
import re
import unicodedata

from exchange_api import cotacao_ou_none
from modules.settings.db import MOEDAS_SUPORTADAS

_NOMES = {
    'R$': 'BRL', 'REAL': 'BRL', 'REAIS': 'BRL',
    '€': 'EUR', 'EURO': 'EUR', 'EUROS': 'EUR',
    'US$': 'USD', 'U$': 'USD', 'DOLAR': 'USD', 'DOLARES': 'USD',
    '£': 'GBP',
}
_CODIGOS = '|'.join(MOEDAS_SUPORTADAS)
# 'REAL' fica de fora: em texto corrido costuma ser outra coisa ("saldo real").
_MOEDA = rf'(?:US\$|U\$|R\$|€|£|(?<!\w)(?:{_CODIGOS}|EUROS?|REAIS|DOLAR(?:ES)?)(?!\w))'
_RE_MOEDA = re.compile(_MOEDA)
_RE_DECLARADA = re.compile(
    rf'(?:MOEDA|DIVISA|CURRENCY|(?:EXTRATO|CONTA|STATEMENT)\s+(?:DE|EM|IN))\W{{0,3}}({_MOEDA})')


def _maiusculas(texto):
    s = unicodedata.normalize('NFD', str(texto).upper())
    return ''.join(c for c in s if unicodedata.category(c) != 'Mn')


def normalizar(valor):
    """'€', 'Reais', 'usd' → código ISO. None quando não é uma moeda conhecida."""
    if valor is None:
        return None
    s = _maiusculas(valor).strip()
    return _NOMES.get(s) or (s if s in MOEDAS_SUPORTADAS else None)


def detectar_em_texto(texto):
    """Moeda referida num cabeçalho ou num valor.

    Uma declaração explícita ("Moeda: EUR") vence. Fora disso, duas moedas diferentes no
    mesmo texto não permitem escolher e o resultado é None.
    """
    s = _maiusculas(texto or '')
    declarada = _RE_DECLARADA.search(s)
    if declarada:
        return normalizar(declarada.group(1))
    encontradas = {normalizar(m) for m in _RE_MOEDA.findall(s)}
    return encontradas.pop() if len(encontradas) == 1 else None


def aplicar_moeda_e_cambio(transacoes, moeda_conta=None):
    """Completa a moeda que falta com a da conta e calcula o equivalente em EUR.

    Sem cotação, `cambio` e `valor_eur` ficam None. O valor na moeda da despesa não muda.
    """
    moeda_conta = normalizar(moeda_conta)
    for t in transacoes:
        t['moeda'] = normalizar(t.get('moeda')) or moeda_conta
        t['cambio'] = cotacao_ou_none(t.get('data') or 'latest', t['moeda']) if t['moeda'] else None
        t['valor_eur'] = None if t['cambio'] is None else round(t['valor_original'] * t['cambio'], 2)
