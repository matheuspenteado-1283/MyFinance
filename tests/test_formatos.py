"""Leitura de extratos pelo agente: ele só vê a forma e o MyFinance converte. Dados inventados."""
import io
import json
import re
import time

import pytest

from amostras import AMOSTRAS, DIGITALIZADO, ESPERADO, ILEGIVEIS, agente_ideal, foto
from modules.extratos import agente as ag, converter
from modules.extratos.abrir import abrir
from modules.extratos.errors import ExtratoError
from modules.extratos.mascara import mascarar

A, B = 'a@t.pt', 'b@t.pt'


@pytest.fixture(autouse=True)
def cotacao(monkeypatch):
    import modules.extratos.moeda as m
    import modules.despesas_mensais.db as d
    for alvo in (m, d):
        monkeypatch.setattr(alvo, 'cotacao_ou_none', lambda _dia, de, para='EUR': {'EUR': 1.0, 'BRL': 0.2}.get(de))


@pytest.fixture
def hermes(monkeypatch):
    """Hermes de mentira. `pedidos` guarda tudo o que saiu do app; `resposta` pode ser trocada."""
    import modules.sid.hermes as h
    monkeypatch.setenv('HERMES_URL', 'https://agente.exemplo')
    monkeypatch.setenv('HERMES_API_KEY', 'chave-de-teste')

    class Falso:
        pedidos = []

        @staticmethod
        def resposta(mensagens):
            return json.dumps(agente_ideal(json.loads(mensagens[1]['content'])))

    falso = Falso()
    falso.pedidos = []

    def perguntar(mensagens, limite):
        assert limite > time.monotonic()
        falso.pedidos.append(json.loads(json.dumps(mensagens)))
        r = falso.resposta(mensagens)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(h, 'perguntar', perguntar)
    return falso


@pytest.fixture
def enviar(db, cliente):
    def fazer(nome, dados, email=A, conta='', **extra):
        return cliente(email).post('/upload', data={'files[]': (io.BytesIO(dados), nome), 'conta_bancaria': conta, **extra})
    return fazer


def linhas(r):
    return sorted((t['data'], t['descricao'], t['valor_original'], t['is_debit']) for t in r.json['transactions'])


# ── Formatos ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('nome', AMOSTRAS)
def test_o_agente_le_todos_os_formatos(nome, enviar, hermes):
    r = enviar(*AMOSTRAS[nome])
    assert r.status_code == 200, r.json
    assert linhas(r) == ESPERADO
    assert [x['como'] for x in r.json['leituras']] == ['agente'] and len(hermes.pedidos) == 1
    assert all(t['receita'] != t['is_debit'] for t in r.json['transactions'])


@pytest.mark.parametrize('nome', AMOSTRAS)
def test_nenhum_dado_do_extrato_sai_do_app(nome, enviar, hermes):
    enviar(*AMOSTRAS[nome], conta='Banco Azul')
    amostra = hermes.pedidos[0][1]['content']
    conteudo = str([x['linhas'] for x in json.loads(amostra)])
    conteudo = re.sub(r"\[(\d+), ", '[', conteudo)   # o número da linha é do app
    assert not re.search(r'[0-8]', conteudo)
    for segredo in ('CONTINENTE', 'UBER', 'TRIP', 'RECEBIDA', 'Exemplo', 'Azul', A):
        assert segredo.lower() not in amostra.lower()
    assert A not in str(hermes.pedidos) and 'Azul' not in str(hermes.pedidos)


def test_mascara_so_deixa_termos_de_extrato():
    assert mascarar('Titular: João da Silva, IBAN PT50 0002 0123') == 'XXXXXXX: XXXX da XXXXX, XXXX XX99 9999 9999'
    assert mascarar('Data Operação;Débito;03/NOV/2026;-1.234,56 €') == 'Data Operação;Débito;99/NOV/9999;-9.999,99 €'
    assert mascarar('maria@exemplo.pt ١٢٣ 日本') == 'XXXXX@XXXXXXX.XX 999 XX'
    assert mascarar('Joa\u0303o') == 'XXXX'


@pytest.mark.parametrize('nome', ILEGIVEIS)
def test_diz_porque_nao_abre(nome, enviar, hermes):
    arquivo, dados, codigo = ILEGIVEIS[nome]
    with pytest.raises(ExtratoError) as e:
        abrir(dados)
    assert e.value.codigo == codigo
    r = enviar(arquivo, dados)
    assert r.status_code == 400 and r.json['error'] == e.value.mensagem and not hermes.pedidos


# ── Aprendizado ──────────────────────────────────────────────────────────────

def test_so_pergunta_uma_vez_por_formato_e_conta(enviar, hermes, db):
    nome, dados = AMOSTRAS['csv com linhas do banco no topo']
    outro = dados.replace(b'Banco Exemplo\n', b'Banco Exemplo\nMais uma linha\n')
    assert enviar(nome, dados, conta='X').json['leituras'][0]['como'] == 'agente'
    r = enviar(nome, outro, conta='X')
    assert r.json['leituras'][0]['como'] == 'formato conhecido' and linhas(r) == ESPERADO
    assert len(hermes.pedidos) == 1
    enviar(nome, dados, conta='Y')
    enviar(nome, dados, conta='X', email=B)
    assert len(hermes.pedidos) == 3
    guardado = str(db.todos("SELECT fingerprint, spec FROM extrato_receitas"))
    assert 'Exemplo' not in guardado and 'CONTINENTE' not in guardado


def test_ler_de_novo_esquece_o_que_estava_errado(enviar, hermes):
    nome, dados = AMOSTRAS['csv simples']
    certo = hermes.resposta
    hermes.resposta = lambda m: json.dumps({**json.loads(certo(m)), 'positivo': 'saida'})
    assert linhas(enviar(nome, dados)) != ESPERADO
    hermes.resposta = certo
    assert linhas(enviar(nome, dados)) != ESPERADO          # guardado
    assert linhas(enviar(nome, dados, reler='1')) == ESPERADO
    assert linhas(enviar(nome, dados)) == ESPERADO and len(hermes.pedidos) == 2


# ── Respostas más ────────────────────────────────────────────────────────────

@pytest.mark.parametrize('ma', ['não sei', '{"colunas": {"data": 99, "descricao": [1], "valor": 2}}', '{"colunas": {}}', '{"folha": 7, "colunas": {}}',
                                '{"folha": 0, "cabecalho": 0, "colunas": {"data": 1, "descricao": [0], "valor": 2}}'])
def test_agente_corrige_uma_resposta_ma(ma, enviar, hermes):
    certo, respostas = hermes.resposta, [ma]
    hermes.resposta = lambda m: respostas.pop() if respostas else certo(m)
    assert linhas(enviar(*AMOSTRAS['csv simples'])) == ESPERADO
    assert len(hermes.pedidos) == 2


def test_o_exemplo_dado_ao_agente_e_json_valido():
    for exemplo in ag._INSTRUCOES.split('Exemplo: ')[1:]:
        ind = json.JSONDecoder().raw_decode(exemplo)[0]
        assert 'linha' not in ind or re.match(ind['linha'], '03/11/2026   LOJA   -25,40   974,60')
    assert ag._objeto(r'{"linha": "^\d+\\s(a|\")"}', 'linha') == {'linha': r'^\d+\s(a|")'}


def test_expressao_lenta_nao_prende_o_servidor(enviar, hermes):
    certo, respostas = hermes.resposta, [json.dumps({'folha': 0, 'linha': r'^(?P<data>\d+)(?P<descricao>(\w+\s?)+)+(?P<valor>!)$'})]
    hermes.resposta = lambda m: respostas.pop() if respostas else certo(m)
    dados = AMOSTRAS['pdf com sinal'][1]
    antes = time.monotonic()
    assert linhas(enviar('a.pdf', dados)) == ESPERADO
    assert time.monotonic() - antes < 5


def test_sem_agente_usa_a_leitura_antiga_e_avisa(enviar, hermes):
    import requests
    hermes.resposta = lambda m: requests.Timeout()
    r = enviar(*AMOSTRAS['csv simples'])
    assert linhas(r) == ESPERADO and r.json['leituras'][0]['como'] == 'leitura antiga'
    assert 'demorou demais' in r.json['leituras'][0]['avisos'][0]
    r = enviar(*AMOSTRAS['docx'])
    assert r.status_code == 400 and 'O agente não leu este arquivo: ele demorou demais' in r.json['error']


def test_o_xls_que_falhou_le_se_mesmo_sem_agente(enviar):
    assert linhas(enviar(*AMOSTRAS['xls que é Excel em XML'])) == ESPERADO


def test_um_arquivo_mau_nao_estraga_os_outros(db, cliente, hermes):
    r = cliente(A).post('/upload', data={'files[]': [(io.BytesIO(AMOSTRAS['csv simples'][1]), 'bom.csv'), (io.BytesIO(b''), 'mau.csv')]})
    assert linhas(r) == ESPERADO and r.json['falhas'] == [{'arquivo': 'mau.csv', 'motivo': 'O arquivo está vazio.'}]


# ── Conversão ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('valor, decimal, esperado', [
    ('1.500,00', ',', (1500, 0)), ('1,500.00', ',', (1500, 0)), ('1.500', ',', (1500, 0)), ('1 234,56 €', ',', (1234.56, 0)), ('-25,4', ',', (25.4, -1)),
    ('25,40-', ',', (25.4, -1)), ('(25,40)', ',', (25.4, -1)), ('25,40 D', ',', (25.4, -1)), ('25,40 C', ',', (25.4, 1)), ('R$ −12,00', ',', (12, -1)),
    ('-', ',', None), ('', ',', None), (-3.5, ',', (3.5, -1)), (float('nan'), ',', None), ("1'234.50", '.', (1234.5, 0)), ('1.234.567,89', ',', (1234567.89, 0))])
def test_valores(valor, decimal, esperado):
    assert converter._numero(valor, decimal) == esperado


@pytest.mark.parametrize('texto, ordem, esperado', [
    ('03/11/2026', 'dma', '2026-11-03'), ('11/03/2026', 'mda', '2026-11-03'), ('03-11-26', 'dma', '2026-11-03'), ('20261103', 'dma', '2026-11-03'),
    ('2026-11-03T10:00:00Z', 'dma', '2026-11-03'), ('3 de novembro de 2026', 'dma', '2026-11-03'), ('Nov 3, 2026', 'dma', '2026-11-03'), ('03 NOV', 'dma', '2026-11-03'),
    ('03/11', 'dma', '2026-11-03'), ('03/11/2026 14:30', 'dma', '2026-11-03'), ('31/02/2026', 'dma', None), ('Total 12', 'dma', None), ('', 'dma', None), ('Compra 3 nov', 'dma', None)])
def test_datas(texto, ordem, esperado):
    assert converter._data(texto, ordem, 2026) == esperado


def _csv(corpo):
    return ('Data;Descrição;Valor;Saldo\n' + corpo).encode()


def test_o_saldo_corrige_o_sinal_que_o_agente_errou(enviar, hermes):
    certo = hermes.resposta
    hermes.resposta = lambda m: json.dumps({**json.loads(certo(m)), 'positivo': 'saida'})
    r = enviar('a.csv', _csv('03/11/2026;COMPRA CONTINENTE;-25,40;974,60\n05/11/2026;UBER TRIP;-12,00;962,60\n10/11/2026;TRANSF RECEBIDA;1.500,00;2.462,60\n'))
    assert [x[3] for x in linhas(r)][1:] == [True, False]


def test_avisa_o_que_ficou_de_fora_e_o_sinal_desconhecido(enviar, hermes):
    r = enviar('a.csv', 'Data;Descrição;Valor\n03/11/2026;LOJA A;10,00\n04/11/2026;LOJA B;20,00\n;Acerto sem data;5,00\n;Saldo final;99,00\n'.encode())
    avisos = r.json['leituras'][0]['avisos']
    assert len(r.json['transactions']) == 2
    assert avisos == ['1 linha com valores ficou de fora, por não parecer lançamentos', 'o arquivo não diz o que entra e o que sai: tratei tudo como receita']


def test_primeira_linha_sem_sinal_conhecido_e_avisada(enviar, hermes):
    r = enviar('a.csv', _csv('03/11/2026;COMPRA CONTINENTE;25,40;974,60\n05/11/2026;UBER TRIP;12,00;962,60\n10/11/2026;TRANSF RECEBIDA;1.500,00;2.462,60\n'))
    assert [x[3] for x in linhas(r)][1:] == [True, False]
    assert r.json['leituras'][0]['avisos'] == ['o arquivo não diz se “COMPRA CONTINENTE” entrou ou saiu: confira']


def test_datas_americanas_provadas_pelo_arquivo(enviar, hermes):
    r = enviar('a.csv', 'Date,Description,Amount\n11/03/2026,LOJA A,-10.00\n11/25/2026,LOJA B,-20.00\n'.encode())
    assert [x[0] for x in linhas(r)] == ['2026-11-03', '2026-11-25']


def test_moeda_do_extrato_ou_nenhuma(enviar, hermes):
    assert {t['moeda'] for t in enviar(*AMOSTRAS['ofx']).json['transactions']} == {'EUR'}
    assert {t['moeda'] for t in enviar(*AMOSTRAS['mt940']).json['transactions']} == {'EUR'}
    assert {t['moeda'] for t in enviar(*AMOSTRAS['csv simples']).json['transactions']} == {None}


# ── Imagens ──────────────────────────────────────────────────────────────────

_LIDO = {'moeda': 'EUR', 'lancamentos': [
    {'data': '2026-11-03', 'descricao': 'COMPRA CONTINENTE', 'valor': -25.4, 'saldo': 974.6}, {'data': '11-05', 'descricao': 'UBER TRIP', 'valor': '-12.00', 'saldo': 962.6},
    {'data': '2026-11-10', 'descricao': 'TRANSF RECEBIDA', 'valor': 1500, 'saldo': 2462.6}]}


@pytest.mark.parametrize('nome, dados', [('a.png', foto()), ('a.pdf', DIGITALIZADO)])
def test_imagem_vai_inteira_para_o_agente(nome, dados, enviar, hermes):
    hermes.resposta = lambda m: 'Aqui está: ' + json.dumps(_LIDO)
    r = enviar(nome, dados)
    assert linhas(r) == ESPERADO
    assert r.json['leituras'][0] | {'arquivo': ''} == {'arquivo': '', 'lancamentos': 3, 'como': 'imagem', 'avisos': ['os valores batem com o saldo de cada linha']}
    assert hermes.pedidos[0][1]['content'][1]['image_url']['url'].startswith('data:image/jpeg;base64,/9j/')
    assert len(str(hermes.pedidos[0])) < 1_000_000 and A not in str(hermes.pedidos)


def test_imagem_com_numeros_que_nao_batem_avisa(enviar, hermes):
    errado = json.loads(json.dumps(_LIDO))
    errado['lancamentos'][1]['valor'] = -72
    errado['lancamentos'].append({'data': None, 'descricao': 'ilegível', 'valor': 3})
    hermes.resposta = lambda m: json.dumps(errado)
    assert enviar('a.png', foto()).json['leituras'][0]['avisos'] == [
        'alguns valores não batem com o saldo da linha: compare com o extrato antes de gravar', '1 linha da imagem sem data ou valor legível ficou de fora']
    hermes.resposta = lambda m: 'Não consigo ver imagens.'
    assert 'ele não conseguiu ler a imagem' in enviar('a.png', foto()).json['error']
    hermes.resposta = lambda m: '{"lancamentos": []}'
    assert 'não encontrou nela lançamentos' in enviar('a.png', foto()).json['error']


# ── Marca da SID ─────────────────────────────────────────────────────────────

def test_tudo_o_que_a_sid_lanca_fica_marcado(db, cliente):
    c = cliente(A)
    db.categorias(A, 'Mercado')
    base = {'data': '2026-12-03', 'valor_original': 10, 'moeda': 'EUR', 'pag1': 10, 'pag2': 0, 'categoria': 'Mercado', 'periodo': '2026-12',
            'conta_bancaria': 'X'}
    lote = [{**base, 'id': '1', 'descricao': 'LOJA A'}, {**base, 'id': '2', 'descricao': 'LOJA B', 'comentarios': 'jantar'},
            {**base, 'id': '3', 'descricao': 'LOJA C', 'comentarios': 'visto SID-301226'}]
    r = c.post('/api/sid/gravar', json={'lancamentos': lote, 'confirmado': True, 'hoje': '2026-12-30'})
    assert r.json['gravados'] == 3 and 'SID-301226' in r.json['resposta']
    r = c.post('/api/sid/lancar', json={'lancamento': {'descricao': 'Almoço', 'valor': 25, 'moeda': 'EUR', 'data': '2026-12-29'},
                                        'confirmado': True, 'hoje': '2026-12-31'})
    assert 'SID-311226' in r.json['resposta']
    assert {d['descricao']: d['comentarios'] for d in db.todos('SELECT descricao, comentarios FROM despesas_mensais')} == {
        'LOJA A': 'SID-301226', 'LOJA B': 'jantar SID-301226', 'LOJA C': 'visto SID-301226', 'Almoço': 'SID-311226'}
    # A marca não faz um lançamento repetido parecer novo.
    r = c.post('/api/sid/gravar', json={'lancamentos': lote[:1], 'confirmado': True, 'hoje': '2027-01-02'})
    assert r.json['gravados'] == 0
