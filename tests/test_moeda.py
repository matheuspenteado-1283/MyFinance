import io

import pandas as pd
import pytest

from modules.extratos.moeda import aplicar_moeda_e_cambio, detectar_em_texto, normalizar
from modules.extratos.parser import _df_to_transactions, process_file

A, B = 'a@t.pt', 'b@t.pt'


@pytest.mark.parametrize('entrada,esperado', [
    ('eur', 'EUR'), ('€', 'EUR'), (' Euro ', 'EUR'), ('R$', 'BRL'), ('Reais', 'BRL'), ('brl', 'BRL'),
    ('US$', 'USD'), ('U$', 'USD'), ('Dólar', 'USD'), ('GBP', 'GBP'), ('£', 'GBP'),
    ('$', None), ('', None), (None, None), (float('nan'), None), ('nan', None), ('XXX', None), ('Crédito', None),
])
def test_normalizar(entrada, esperado):
    assert normalizar(entrada) == esperado


@pytest.mark.parametrize('texto,esperado', [
    ('Extrato de conta em EUR', 'EUR'), ('Montante (€)', 'EUR'), ('Valor (R$)', 'BRL'), ('Valor US$', 'USD'),
    ('Data Descrição Valor', None), ('EUROPA SEGUROS', None), ('NEURO CLINICA', None),
    ('Saldo 10 EUR, câmbio USD', None),                       # duas moedas: não escolhe
    ('Moeda: BRL. Compras em USD e EUR', 'BRL'),              # declaração explícita vence
    ('Currency EUR / USD purchases', 'EUR'),
])
def test_detectar_em_texto(texto, esperado):
    assert detectar_em_texto(texto) == esperado


def _ler(linhas, colunas, filepath='x.csv'):
    return _df_to_transactions(pd.DataFrame(linhas, columns=colunas), filepath=filepath)


def test_simbolo_na_linha_vence_o_cabecalho():
    t = _ler([['01/12/2026', 'A', 'R$ -10,00'], ['01/12/2026', 'B', '-5,00']], ['Data', 'Descrição', 'Valor (EUR)'])
    assert [x['moeda'] for x in t] == ['BRL', 'EUR']


def test_coluna_de_moeda():
    t = _ler([['01/12/2026', 'A', -10, 'usd'], ['01/12/2026', 'B', -5, None]], ['Data', 'Descrição', 'Valor', 'Moeda'])
    assert [x['moeda'] for x in t] == ['USD', None]


def test_sem_indicacao_nao_assume():
    t = _ler([['01/12/2026', 'A', -10]], ['Data', 'Descrição', 'Valor'])
    assert t[0]['moeda'] is None and t[0]['cambio'] is None and t[0]['valor_eur'] is None
    t = _ler([['01/12/2026', 'A', 10, None]], ['Data', 'Descrição', 'Débito', 'Crédito'])
    assert t[0]['moeda'] is None and t[0]['is_debit']


def test_nome_do_arquivo_nao_decide():
    assert _ler([['01/12/2026', 'A', -10]], ['Data', 'Descrição', 'Valor (EUR)'], 'br_itau.csv')[0]['moeda'] == 'EUR'
    assert _ler([['01/12/2026', 'A', -10]], ['Data', 'Descrição', 'Valor'], 'santander.csv')[0]['moeda'] is None


def test_moeda_declarada_acima_da_tabela():
    linhas = [['Conta à ordem', 'Moeda: EUR', None], ['Data', 'Descrição', 'Valor'], ['01/12/2026', 'A', -10]]
    assert _ler(linhas, ['a', 'b', 'c'])[0]['moeda'] == 'EUR'


def test_ofx_usa_a_moeda_do_arquivo(tmp_path):
    f = tmp_path / 'e.xml'
    f.write_text('<OFX><STMTRS><CURDEF>BRL</CURDEF><BANKTRANLIST><STMTTRN><DTPOSTED>20261203120000</DTPOSTED>'
                 '<TRNAMT>-62.90</TRNAMT><MEMO>DROGASIL</MEMO></STMTTRN></BANKTRANLIST></STMTRS></OFX>')
    t = process_file(str(f))
    assert [(x['data'], x['descricao'], x['valor_original'], x['moeda'], x['is_debit']) for x in t] == \
        [('2026-12-03', 'DROGASIL', 62.9, 'BRL', True)]


def test_aplicar_moeda_e_cambio(monkeypatch):
    import modules.extratos.moeda as m
    monkeypatch.setattr(m, 'cotacao_ou_none', lambda d, de, para='EUR': {'EUR': 1.0, 'BRL': 0.16}.get(de))
    def linha(moeda):
        return {'data': '2026-12-01', 'valor_original': 100.0, 'moeda': moeda, 'cambio': None, 'valor_eur': None}

    t = [linha('BRL'), linha(None), linha('USD')]
    aplicar_moeda_e_cambio(t, moeda_conta='EUR')
    assert [(x['moeda'], x['cambio'], x['valor_eur']) for x in t] == \
        [('BRL', 0.16, 16.0), ('EUR', 1.0, 100.0), ('USD', None, None)]
    t = [linha(None)]
    aplicar_moeda_e_cambio(t)
    assert t[0]['moeda'] is None and t[0]['valor_eur'] is None


def test_moeda_da_conta(db, cliente):
    c = cliente(A)
    assert c.post('/api/cad_contas', json={'descricao': 'Itaú', 'moeda': 'brl'}).status_code == 200
    assert c.post('/api/cad_contas', json={'descricao': 'Outra', 'moeda': ''}).status_code == 200
    cliente(B).post('/api/cad_contas', json={'descricao': 'Itaú', 'moeda': 'EUR'})
    from modules.cadastros.db.contas import get_moeda_conta
    assert get_moeda_conta(A, 'Itaú') == 'BRL'
    assert get_moeda_conta(A, 'Outra') is None and get_moeda_conta(A, 'x') is None and get_moeda_conta(A, None) is None
    conta = [x for x in c.get('/api/cad_contas').json if x['descricao'] == 'Itaú'][0]
    # Uma tela antiga em cache não envia o campo: a moeda não se perde.
    c.put(f"/api/cad_contas/{conta['id']}", json={'descricao': 'Itaú', 'agencia': '1'})
    assert get_moeda_conta(A, 'Itaú') == 'BRL'
    c.put(f"/api/cad_contas/{conta['id']}", json={'descricao': 'Itaú', 'moeda': ''})
    assert get_moeda_conta(A, 'Itaú') is None


def test_guardar_moeda_na_conta_a_partir_da_revisao(db, cliente):
    c = cliente(A)
    c.post('/api/cad_contas', json={'descricao': 'Itaú', 'comentarios': 'manter'})
    cid = c.get('/api/cad_contas').json[0]['id']
    assert cliente(B).post(f'/api/cad_contas/{cid}/moeda', json={'moeda': 'BRL'}).status_code == 404
    assert c.post(f'/api/cad_contas/{cid}/moeda', json={'moeda': 'zzz'}).status_code == 400
    assert c.post(f'/api/cad_contas/{cid}/moeda', json={'moeda': 'BRL'}).status_code == 200
    conta = c.get('/api/cad_contas').json[0]
    assert (conta['moeda'], conta['comentarios']) == ('BRL', 'manter')


def test_importar_contas_conserva_a_moeda(db, cliente):
    c = cliente(A)
    c.post('/api/cad_contas', json={'descricao': 'Itaú', 'moeda': 'BRL'})
    r = c.post('/api/upload_contas', data={'file': (io.BytesIO('descricao,agencia\nItaú,1\n'.encode()), 'c.csv')})
    assert r.status_code == 200
    assert c.get('/api/cad_contas').json[0]['moeda'] == 'BRL'


def _upload_dm(c, csv, **extra):
    return c.post('/api/despesas_mensais/upload',
                  data={'file': (io.BytesIO(csv.encode()), 'd.csv'), 'mes': '2026-12', **extra}).json


def test_planilha_de_despesas_conserva_a_moeda(db, cliente):
    c = cliente(A)
    r = _upload_dm(c, 'data,descricao,valor,moeda,cambio eur\n2026-12-01,A,10,USD,\n2026-12-01,B,10,BRL,0.16\n'
                      '2026-12-01,C,10,EUR,\n')
    assert [(x['moeda'], x['cambio_eur'], x['valor_eur']) for x in r['data']] == \
        [('USD', None, None), ('BRL', 0.16, 1.6), ('EUR', 1.0, 10.0)]


def test_planilha_de_despesas_com_linha_sem_moeda_pergunta(db, cliente):
    csv = 'data,descricao,valor,moeda\n2026-12-01,A,10,USD\n2026-12-01,B,10,\n'
    assert _upload_dm(cliente(A), csv)['needs_moeda'] is True
    # A moeda escolhida só completa as linhas que não a têm.
    assert [x['moeda'] for x in _upload_dm(cliente(A), csv, moeda='BRL')['data']] == ['USD', 'BRL']


def test_revolut_usa_a_coluna_de_moeda(db, cliente):
    r = _upload_dm(cliente(A), 'Started Date,Description,Amount,Currency\n2026-12-01,A,-10,BRL\n')
    assert r['data'][0]['moeda'] == 'BRL' and r['data'][0]['valor_eur'] is None
    r = _upload_dm(cliente(A), 'Started Date,Description,Amount\n2026-12-01,A,-10\n')
    assert r.get('needs_moeda') is True
