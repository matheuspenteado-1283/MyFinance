import pytest
import requests

import exchange_api
from exchange_api import CotacaoIndisponivel, cotacao_ou_none, get_exchange_rate

A = 'a@t.pt'


class Resposta:
    def __init__(self, corpo, status=200):
        self.corpo, self.status_code = corpo, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)

    def json(self):
        return self.corpo


def _servico(monkeypatch, resposta):
    pedidos = []

    def get(url, **_k):
        pedidos.append(url)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    monkeypatch.setattr(exchange_api.requests, 'get', get)
    return pedidos


def test_falha_de_rede_lanca_e_nao_inventa():
    with pytest.raises(CotacaoIndisponivel):
        get_exchange_rate('2026-12-01', 'BRL')
    assert cotacao_ou_none('2026-12-01', 'BRL') is None


@pytest.mark.parametrize('data', ['ontem', '', None, '32/12/2026'])
def test_data_invalida_lanca(data):
    with pytest.raises(CotacaoIndisponivel):
        get_exchange_rate(data, 'BRL')


def test_data_portuguesa_e_aceite(monkeypatch):
    pedidos = _servico(monkeypatch, Resposta({'rates': {'EUR': 0.16}}))
    assert get_exchange_rate('01/12/2026', 'BRL') == 0.16
    assert '2026-12-01' in pedidos[0]


def test_importar_reservas_sem_cotacao_conserva_as_existentes(db, cliente):
    import io
    db.exec("INSERT INTO reservas_posicoes (user_email, banco, moeda) VALUES (%s,'Antiga','EUR')", (A,))
    r = cliente(A).post('/api/upload_reservas', data={
        'file': (io.BytesIO(b'banco,moeda,data_inv,valor_inv\nNova,BRL,2026-12-01,10\n'), 'r.csv')})
    assert r.status_code == 503
    assert db.todos('SELECT banco FROM reservas_posicoes') == [{'banco': 'Antiga'}]


def test_mesma_moeda_nao_usa_rede():
    assert get_exchange_rate('2026-12-01', 'eur', 'EUR') == 1.0


def test_servico_fora_nao_trava_um_extrato_longo(monkeypatch):
    pedidos = _servico(monkeypatch, requests.ConnectionError('fora'))
    assert [cotacao_ou_none(f'2026-11-{d % 28 + 1:02d}', 'BRL') for d in range(100)] == [None] * 100
    assert len(pedidos) <= 3


def test_moeda_desconhecida_nao_bloqueia_as_outras(monkeypatch):
    _servico(monkeypatch, Resposta({}, 404))
    assert cotacao_ou_none('2026-12-01', 'XYZ') is None
    _servico(monkeypatch, Resposta({'rates': {'EUR': 0.16}}))
    assert get_exchange_rate('2026-12-01', 'BRL') == 0.16


def test_api_cotacao_devolve_503(cliente):
    r = cliente(A).get('/api/cotacao?from=BRL&to=EUR')
    assert r.status_code == 503 and r.json['error']


def test_reserva_sem_cotacao_nao_grava(db, cliente):
    r = cliente(A).post('/api/reservas/posicoes', json={
        'banco': 'X', 'tp_reserva': 'CDB', 'moeda': 'BRL', 'data_inicio': '2026-12-01',
        'valor_investido_inicial': 100})
    assert r.status_code == 503 and r.json['error']
    assert db.valor('SELECT COUNT(*) FROM reservas_posicoes') == 0


def test_resumo_de_reservas_sem_cotacao_avisa(db, cliente):
    from modules.reservas.db import get_resumo
    db.exec("INSERT INTO investimentos_posicoes (user_email, banco, tp_investimento, moeda, "
            "valor_investido_inicial) VALUES (%s,'X','CDB','BRL',100)", (A,))
    resumo = get_resumo(A, 'EUR')
    assert resumo['total_consolidado']['incompleto'] is True
    assert resumo['total_consolidado']['valor_atual'] == 0
    assert get_resumo(A, 'BRL')['total_consolidado']['moeda'] == 'EUR'
