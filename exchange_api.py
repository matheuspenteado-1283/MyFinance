import datetime
import re
import time

import requests

# Cache em memória para não repetir pedidos durante o mesmo processamento.
# Formato: { "YYYY-MM-DD_DE_PARA": cotacao }
_rate_cache = {}

# Depois de uma falha de rede, não se volta a tentar durante este tempo. Sem isto, um
# extrato de 100 linhas com o serviço em baixo esgotava o limite de 120 s do servidor.
_PAUSA_APOS_FALHA = 60
_fora_ate = 0.0


class CotacaoIndisponivel(Exception):
    """Não há cotação para a data e a moeda pedidas. Nunca se assume 1,0."""


def limpar_estado():
    global _fora_ate
    _rate_cache.clear()
    _fora_ate = 0.0


def _data_iso(data):
    s = str(data or '').strip()
    if s == 'latest':
        return s
    m = re.match(r'^(\d{2})/(\d{2})/(\d{4})', s)
    if m:
        s = f'{m.group(3)}-{m.group(2)}-{m.group(1)}'
    try:
        dia = datetime.datetime.strptime(s[:10], '%Y-%m-%d').date()
    except ValueError:
        raise CotacaoIndisponivel(f'Data inválida para a cotação: {data!r}')
    return 'latest' if dia > datetime.date.today() else dia.isoformat()


def get_exchange_rate(date_str: str, from_currency: str, to_currency: str = 'EUR') -> float:
    """Cotação histórica na data indicada (YYYY-MM-DD, DD/MM/YYYY ou 'latest').

    Lança CotacaoIndisponivel quando não a consegue obter.
    """
    global _fora_ate
    de = (from_currency or '').upper().strip()
    para = (to_currency or '').upper().strip()
    if not de or not para:
        raise CotacaoIndisponivel('Moeda não indicada')
    if de == para:
        return 1.0

    data = _data_iso(date_str)
    chave = f'{data}_{de}_{para}'
    if chave in _rate_cache:
        return _rate_cache[chave]
    if time.monotonic() < _fora_ate:
        raise CotacaoIndisponivel('Serviço de cotação indisponível')

    url = f'https://api.frankfurter.app/{data}?from={de}&to={para}'
    erro = None
    for _tentativa in range(3):
        try:
            resposta = requests.get(url, timeout=8)
            if 400 <= resposta.status_code < 500 and resposta.status_code != 429:
                # O serviço respondeu: esta moeda ou data não existe. As outras continuam a valer.
                raise CotacaoIndisponivel(f'Sem cotação de {de} para {para} em {data}')
            resposta.raise_for_status()
            cotacao = (resposta.json().get('rates') or {}).get(para)
            if not cotacao:
                raise CotacaoIndisponivel(f'Sem cotação de {de} para {para} em {data}')
            _rate_cache[chave] = float(cotacao)
            return _rate_cache[chave]
        except CotacaoIndisponivel:
            raise
        except Exception as e:
            erro = e

    _fora_ate = time.monotonic() + _PAUSA_APOS_FALHA
    print(f'Erro ao buscar cotação de {de} na data {data}: {erro}')
    raise CotacaoIndisponivel('Serviço de cotação indisponível')


def cotacao_ou_none(date_str: str, from_currency: str, to_currency: str = 'EUR'):
    try:
        return get_exchange_rate(date_str, from_currency, to_currency)
    except CotacaoIndisponivel:
        return None
