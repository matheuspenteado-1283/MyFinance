import io

import pytest

A, B = 'a@t.pt', 'b@t.pt'
CSV = 'Data,Descrição,Valor (R$)\n03/12/2026,DROGASIL,"-62,90"\n04/12/2026,LIDL,"-10,00"\n05/12/2026,LOJA NOVA,"-5,00"\n'
SEM_MOEDA = 'Data,Descrição,Valor\n03/12/2026,DROGASIL,-62.90\n'


@pytest.fixture
def cotacao(monkeypatch):
    import modules.extratos.moeda as m
    import modules.despesas_mensais.db as d
    tabela = {'EUR': 1.0, 'BRL': 0.16}

    def fake(_data, de, para='EUR'):
        return tabela.get(de)

    monkeypatch.setattr(m, 'cotacao_ou_none', fake)
    monkeypatch.setattr(d, 'cotacao_ou_none', fake)
    import modules.extratos.routes as r
    monkeypatch.setattr(r, 'cotacao_ou_none', fake)
    return tabela


def _upload(c, csv, conta=''):
    return c.post('/upload', data={'files[]': (io.BytesIO(csv.encode()), 'e.csv'), 'conta_bancaria': conta})


def _para_gravar(t, **extra):
    return {'data': t['data'], 'descricao': t['descricao'], 'valor_original': t['valor_original'],
            'moeda': t['moeda'], 'cambio_eur': t['cambio'], 'valor_eur': t['valor_eur'], 'usr1': t['valor_original'],
            'usr2': 0, 'categoria_final': t['categoria'], 'conta_bancaria': 'Itaú', 'mes_referencia': '2026-12', **extra}


def test_upload_exige_login(app, db):
    assert _upload(app.test_client(), CSV).status_code == 401


def test_importacao_completa(db, cliente, cotacao):
    db.categorias(A, 'Saúde', 'Mercado')
    db.despesa(A, 'Drogasil', 'Saúde')
    db.despesa(A, 'LIDL', 'Mercado')
    db.despesa(A, 'Lidl', 'Saúde')
    c = cliente(A)
    r = _upload(c, CSV)
    assert r.status_code == 200, r.json
    t = r.json['transactions']
    assert [(x['moeda'], x['valor_original'], x['valor_eur']) for x in t] == \
        [('BRL', 62.9, 10.06), ('BRL', 10.0, 1.6), ('BRL', 5.0, 0.8)]
    assert [(x['categoria'], x['origem']) for x in t] == \
        [('Saúde', 'historico'), ('Não Categorizado', 'sugestao'), ('Não Categorizado', 'nenhuma')]
    assert t[1]['sugestao'] in ('Mercado', 'Saúde')

    medicao = db.todos('SELECT * FROM categorizacao_medicoes')[0]
    assert (medicao['user_email'], medicao['total'], medicao['historico'], medicao['sugestao'],
            medicao['nenhuma'], medicao['correcao']) == (A, 3, 1, 1, 1, 0)

    assert c.post('/api/despesas_mensais/batch', json=[_para_gravar(x) for x in t]).status_code == 200
    gravado = db.todos("SELECT moeda, valor_original::numeric(9,2)::text v FROM despesas_mensais "
                       "WHERE descricao='DROGASIL'")
    assert gravado == [{'moeda': 'BRL', 'v': '62.90'}]


def test_moeda_da_conta_completa_o_extrato(db, cliente, cotacao):
    c = cliente(A)
    c.post('/api/cad_contas', json={'descricao': 'Itaú', 'moeda': 'BRL'})
    assert _upload(c, SEM_MOEDA, 'Itaú').json['transactions'][0]['moeda'] == 'BRL'
    # A conta de outro usuário com o mesmo nome não conta.
    assert _upload(cliente(B), SEM_MOEDA, 'Itaú').json['transactions'][0]['moeda'] is None


def test_sem_moeda_nao_grava_nada(db, cliente, cotacao):
    c = cliente(A)
    t = _upload(c, SEM_MOEDA).json['transactions'][0]
    assert (t['moeda'], t['cambio'], t['valor_eur']) == (None, None, None)
    ok = _para_gravar({**t, 'moeda': 'EUR', 'descricao': 'OK'})
    r = c.post('/api/despesas_mensais/batch', json=[ok, _para_gravar(t)])
    assert r.status_code == 400 and 'moeda' in r.json['error'].lower()
    assert db.valor('SELECT COUNT(*) FROM despesas_mensais') == 0


def test_cotacoes_em_lote(db, cliente, cotacao):
    r = cliente(A).post('/extratos/cotacoes', json={'itens': [
        {'data': '2026-12-01', 'moeda': 'BRL'}, {'data': None, 'moeda': 'EUR'},
        {'data': '2026-12-01', 'moeda': 'USD'}, {'data': 'x', 'moeda': None}]})
    assert r.json == {'cotacoes': [0.16, 1.0, None, None]}


def test_sem_cotacao_grava_e_recalcula_depois(db, cliente, cotacao):
    c = cliente(A)
    del cotacao['BRL']
    t = _upload(c, CSV).json['transactions']
    assert [x['valor_eur'] for x in t] == [None] * 3
    linhas = [_para_gravar(x) for x in t]
    linhas[0]['receita'] = 1
    c.post('/api/despesas_mensais/batch', json=linhas)
    from modules.receitas_mensais.db import sync_receitas_from_despesas_mensais
    sync_receitas_from_despesas_mensais(A, '2026-12')
    db.despesa(B, moeda='BRL')
    assert c.get('/api/despesas_mensais/sem_cotacao').json == {'total': 3}
    assert c.post('/api/despesas_mensais/recalcular_eur').json == {'atualizados': 0, 'restantes': 3}
    cotacao['BRL'] = 0.16
    assert c.post('/api/despesas_mensais/recalcular_eur').json == {'atualizados': 3, 'restantes': 0}
    assert db.valor("SELECT valor_eur::numeric(9,2)::text FROM despesas_mensais WHERE descricao='DROGASIL'") == '10.06'
    assert db.valor('SELECT valor_eur::numeric(9,2)::text FROM receitas_mensais') == '10.06'
    assert db.valor('SELECT valor_eur FROM despesas_mensais WHERE user_email=%s', (B,)) is None


def test_medicao_e_do_dono(db, cliente, cotacao):
    c = cliente(A)
    mid = _upload(c, CSV).json['medicao_id']
    corpo = {'confirmadas': 1, 'corrigidas': 2, 'nao_categorizadas': 0}
    assert cliente(B).post(f'/extratos/medicoes/{mid}', json=corpo).status_code == 404
    assert cliente(A).post(f'/extratos/medicoes/{mid}', json={'confirmadas': 'x'}).status_code == 400
    assert cliente(A).post(f'/extratos/medicoes/{mid}', json=corpo).status_code == 200
    m = db.todos('SELECT confirmadas, corrigidas, nao_categorizadas FROM categorizacao_medicoes')[0]
    assert m == corpo


def test_falha_na_medicao_nao_impede_a_importacao(db, cliente, cotacao, monkeypatch):
    import modules.extratos.routes as r

    def falha(*_a, **_k):
        raise RuntimeError('sem banco')

    monkeypatch.setattr(r, 'criar_medicao', falha)
    resposta = _upload(cliente(A), CSV)
    assert resposta.status_code == 200 and resposta.json['medicao_id'] is None


def test_arquivos_com_o_mesmo_nome_nao_se_misturam():
    from config import caminho_upload
    a, b = caminho_upload('up', '../extrato.csv'), caminho_upload('up', '../extrato.csv')
    assert a != b and a.startswith('up/') and a.endswith('_extrato.csv') and '..' not in a
