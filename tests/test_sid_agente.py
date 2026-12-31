"""A SID a trabalhar com um Hermes de mentira, que segue um guião: chama ferramentas e no fim responde."""
import io
import json
import re

import pytest

A, B = 'a@t.pt', 'b@t.pt'
HOJE = '2026-12-31'


@pytest.fixture(autouse=True)
def cotacao(monkeypatch):
    import modules.sid.ferramentas as f
    import modules.sid.operacoes as o
    for m in (f, o):
        monkeypatch.setattr(m, 'cotacao_ou_none', lambda d, de, para='EUR': {'EUR': 1.0, 'BRL': 0.16, 'USD': 0.9}.get(de))


@pytest.fixture
def hermes(monkeypatch):
    """guiao: lista de respostas; um dict é uma chamada de ferramenta e uma exceção é uma falha."""
    import modules.sid.hermes as h
    monkeypatch.setenv('HERMES_URL', 'https://agente.exemplo/')
    monkeypatch.setenv('HERMES_API_KEY', 'chave-de-teste')

    class Guiao:
        def __init__(self):
            self.guiao, self.pedidos = [], []

        def __call__(self, *respostas):
            self.guiao = list(respostas)

        def enviado(self):
            return json.dumps([k['json'] for _, k in self.pedidos], ensure_ascii=False)

        def resultado(self, i=-1):
            """O último resultado de ferramenta que o agente recebeu no pedido i."""
            texto = self.pedidos[i][1]['json']['messages'][-1]['content']
            return json.loads(re.search(r'\[Resultado de \w+\] (\{.*)', texto, re.S)[1])
    g = Guiao()

    def post(url, **k):
        g.pedidos.append((url, k))
        r = g.guiao.pop(0) if g.guiao else 'Fim do guião.'
        if callable(r):
            r = r()
        if isinstance(r, Exception):
            raise r
        resposta = h.requests.Response()
        if isinstance(r, list):   # a resposta inteira do Hermes, tal como ele a manda
            resposta.status_code, resposta._content = 200, json.dumps(r[0]).encode()
            return resposta
        resposta.status_code = r if isinstance(r, int) else 200
        conteudo = json.dumps(r, ensure_ascii=False) if isinstance(r, dict) else r
        resposta._content = json.dumps({'choices': [{'message': {'content': conteudo}}]}).encode()
        return resposta
    monkeypatch.setattr(h.requests, 'post', post)
    return g


def usa(ferramenta, **args):
    return {'ferramenta': ferramenta, 'args': args}


class Conversa:
    def __init__(self, c, hermes):
        self.c, self.hermes, self.id, self.r = c, hermes, None, None

    def diz(self, texto, *guiao, linhas=(), **extra):
        self.hermes(*guiao)
        r = self.c.post('/api/sid/mensagem', json={'mensagem': texto, 'conversa': self.id, 'hoje': HOJE, 'fuso': 0,
                                                   'lancamentos': list(linhas), **extra})
        assert r.status_code == 200, r.data
        self.r, self.id = r.json, r.json['conversa']
        return self.r

    def propoe(self, *operacoes, texto='faz isso', **k):
        return self.diz(texto, usa('propor', operacoes=list(operacoes)), 'Preparei.', **k)

    def confirma(self, **k):
        corpo = {'conversa': self.id, 'proposta': (self.r.get('proposta') or {}).get('id'), 'confirmado': True, **k}
        return self.c.post('/api/sid/confirmar', json=corpo).json

    def desfaz(self, op_id):
        return self.c.post(f'/api/sid/desfazer_operacao/{op_id}', json={'confirmado': True, 'conversa': self.id})


@pytest.fixture
def sid(cliente, hermes):
    return Conversa(cliente(A), hermes)


@pytest.fixture
def dados(db):
    db.categorias(A, 'Mercado', 'Transporte', 'Lazer')
    db.categorias(A, 'Salário', tabela='cad_receitas', coluna='descricao')
    db.categorias(A, 'Itaú', 'Wise', tabela='cad_contas', coluna='descricao')
    db.despesa(A, 'UBER TRIP 1', 'Lazer', valor=10, usr1='7', usr2='3', mes='2026-11', data='2026-11-05', valor_eur=10)
    db.despesa(A, 'UBER TRIP 2', 'Lazer', valor=20, usr1='20', valor_eur=20)
    db.despesa(A, 'CONTINENTE', 'Mercado', valor=30, usr1='30', valor_eur=30)
    db.despesa(B, 'UBER TRIP 3', 'Mercado', valor=40, usr1='40', valor_eur=40)
    db.exec("UPDATE despesas_mensais SET criado_em='2026-12-30 10:00:00' WHERE descricao <> 'CONTINENTE'")
    db.exec("UPDATE despesas_mensais SET criado_em='2026-12-01 10:00:00', comentarios='meu' WHERE descricao = 'CONTINENTE'")
    return db


def linhas(db, tabela='despesas_mensais'):
    return {r['id']: r for r in db.todos(f'SELECT * FROM {tabela} ORDER BY id')}


# ── O pedido que falhou ──────────────────────────────────────────────────────

def test_o_pedido_que_falhou(dados, sid, hermes):
    antes = linhas(dados)
    filtro = [{'campo': 'gravado_em', 'op': 'igual', 'valor': '2026-12-30'}]
    r = sid.diz('Altere os comentários das despesas lançados em 30.12.26 colocando SID-301226',
                usa('consultar', area='despesas', filtros=filtro),
                usa('propor', operacoes=[{'area': 'despesas', 'tipo': 'alterar', 'filtros': filtro, 'valores': {'comentarios': 'SID-301226'}}]),
                'Encontrei 2 despesas e preparei o comentário SID-301226.')
    assert '30.12.26' in hermes.pedidos[0][1]['json']['messages'][-1]['content']
    assert r['proposta']['passos'][0]['titulo'] == 'Alterar 2 linhas em Despesas Mensais'
    assert r['proposta']['passos'][0]['mudancas'] == ['Comentários: “SID-301226”'] and r['proposta']['botao'] == 'Alterar 2'
    assert linhas(dados) == antes   # propor não grava
    f = sid.confirma()
    assert f['resposta'] == 'Pronto: alterei 2 linhas em Despesas Mensais.' and f['areas'] == ['despesas']
    depois = linhas(dados)
    assert [t['comentarios'] for t in depois.values()] == ['SID-301226', 'SID-301226', 'meu', None]
    assert {i: {**t, 'comentarios': 0} for i, t in depois.items()} == {i: {**t, 'comentarios': 0} for i, t in antes.items()}
    assert 'repus 2 linhas' in sid.desfaz(f['operacao_id']).json['resposta']
    assert linhas(dados) == antes
    assert sid.desfaz(f['operacao_id']).status_code == 404


def test_lembra_se_da_conversa(dados, sid, hermes):
    sid.diz('quanto gastei de Uber em dezembro?', usa('consultar', area='despesas', medidas=['soma:valor_eur']), 'EUR 20,00.')
    sid.diz('e em novembro?', 'EUR 10,00.')
    textos = [m['content'] for m in hermes.pedidos[-1][1]['json']['messages']]
    assert any('quanto gastei de Uber' in t for t in textos) and 'EUR 20,00.' in textos and textos[-1] == 'e em novembro?'
    assert [m['role'] for m in hermes.pedidos[-1][1]['json']['messages']] == ['system', 'user', 'assistant', 'user', 'assistant', 'user']


def test_texto_corrido_e_a_resposta(dados, sid):
    r = sid.diz('olá', 'Olá! Em que **posso** ajudar?')
    assert r['resposta'] == 'Olá! Em que **posso** ajudar?' and 'proposta' not in r


def test_sabe_o_que_foi_confirmado_ou_nao(dados, sid, hermes):
    op = {'area': 'despesas', 'tipo': 'alterar', 'ids': [3], 'valores': {'comentarios': 'x'}}
    sid.propoe(op)
    velha = sid.r
    sid.propoe(op, texto='afinal só esta')
    assert 'deixou de valer' in hermes.enviado()
    nova, sid.r = sid.r, velha
    assert 'já não está de pé' in sid.confirma()['resposta']
    sid.r = nova
    assert 'Pronto' in sid.confirma()['resposta']
    assert 'já não está de pé' in sid.confirma()['resposta']   # dois cliques gravam uma vez
    sid.diz('e agora?', 'Já está.')
    assert 'O usuário confirmou. Pronto: alterei 1 linha' in hermes.pedidos[-1][1]['json']['messages'][-1]['content']


@pytest.mark.parametrize('sim', [None, False, 'true', 1])
def test_sem_confirmacao_nada_se_grava(dados, sid, sim):
    antes = linhas(dados)
    sid.propoe({'area': 'despesas', 'tipo': 'apagar', 'todas': True})
    assert 'confirmação' in sid.confirma(confirmado=sim)['resposta']
    assert linhas(dados) == antes and dados.valor('SELECT COUNT(*) FROM sid_operacoes') == 0


def test_cancelar_retira_a_proposta(dados, sid):
    sid.propoe({'area': 'despesas', 'tipo': 'apagar', 'ids': [1]})
    sid.c.post('/api/sid/cancelar', json={'conversa': sid.id, 'proposta': sid.r['proposta']['id']})
    assert 'já não está de pé' in sid.confirma()['resposta'] and len(linhas(dados)) == 4


# ── Alterar e inserir ────────────────────────────────────────────────────────

def test_altera_descricao_data_e_valor(dados, sid):
    sid.propoe({'area': 'despesas', 'tipo': 'alterar', 'linhas': [
        {'id': 1, 'descricao': 'Táxi', 'valor_original': 50}, {'id': 2, 'data': '2026-10-02', 'moeda': 'BRL'}]})
    muda = sid.r['proposta']['passos'][0]['exemplos'][0]['mudancas']
    assert {'campo': 'Valor', 'tipo': 'outro', 'antes': 'EUR 10,00', 'depois': 'EUR 50,00'} in muda
    sid.confirma()
    t = linhas(dados)
    # A divisão mantém a proporção e o EUR acompanha.
    assert (t[1]['descricao'], t[1]['valor_original'], float(t[1]['usr1']), float(t[1]['usr2']), t[1]['valor_eur'], t[1]['status_pago']) == \
        ('Táxi', 50, 35, 15, 50, 'OK')
    assert (t[2]['data'], t[2]['moeda'], round(t[2]['cambio_eur'], 2), round(t[2]['valor_eur'], 2), t[2]['mes_referencia']) == \
        ('2026-10-02', 'BRL', 0.16, 3.2, '2026-12')


def test_contas_sobre_o_valor_atual(dados, sid):
    sid.propoe({'area': 'despesas', 'tipo': 'alterar', 'ids': [3], 'valores': {
        'comentarios': {'acrescentar': 'SID-301226'}, 'valor_original': {'multiplicar': 1.1}, 'descricao': {'trocar': ['continente', 'Pingo Doce']}}})
    sid.confirma()
    t = linhas(dados)[3]
    assert (t['comentarios'], t['valor_original'], t['descricao']) == ('meu SID-301226', 33, 'Pingo Doce')


def test_avisa_quando_apaga_um_texto(dados, sid):
    r = sid.propoe({'area': 'despesas', 'tipo': 'alterar', 'ids': [3], 'valores': {'comentarios': 'outro'}})
    assert r['proposta']['avisos'] == ['Em 1 linha, o que está agora em Comentários é substituído.']


def test_categoria_ensina_os_proximos_e_desfaz(dados, sid):
    r = sid.propoe({'area': 'despesas', 'tipo': 'alterar', 'filtros': [{'campo': 'descricao', 'op': 'contem', 'valor': 'uber'}],
                    'valores': {'categoria_final': 'transporte'}})
    assert any('próximos' in a for a in r['proposta']['avisos'])
    f = sid.confirma()
    assert linhas(dados)[1]['categoria_final'] == 'Transporte'
    assert dados.valor('SELECT COUNT(*) FROM categorias_aprendidas') == 2
    sid.desfaz(f['operacao_id'])
    assert dados.valor('SELECT COUNT(*) FROM categorias_aprendidas') == 0


def test_insere_despesa_com_a_marca(dados, sid):
    r = sid.propoe({'area': 'despesas', 'tipo': 'inserir', 'linhas': [
        {'descricao': 'Almoço', 'valor_original': 25, 'moeda': 'BRL', 'comentarios': 'com o time'},
        {'descricao': 'Uber', 'valor_original': 9.5, 'moeda': 'EUR', 'data': '2026-12-20', 'categoria_final': 'Transporte'}]})
    assert r['proposta']['botao'] == 'Inserir 2'
    f = sid.confirma()
    novas = [t for t in linhas(dados).values() if t['id'] > 4]
    assert [(t['user_email'], t['data'], t['descricao'], t['moeda'], t['categoria_final'], t['comentarios'], t['mes_referencia'],
             t['status_pago'], float(t['usr1']), round(t['valor_eur'], 2), t['receita']) for t in novas] == [
        (A, HOJE, 'Almoço', 'BRL', 'Não Categorizado', 'com o time SID-311226', '2026-12', 'OK', 25, 4, 0),
        (A, '2026-12-20', 'Uber', 'EUR', 'Transporte', 'SID-311226', '2026-12', 'OK', 9.5, 9.5, 0)]
    assert all(t['criado_em'] for t in novas)
    sid.desfaz(f['operacao_id'])
    assert len(linhas(dados)) == 4


def test_nao_repete_uma_despesa_igual(dados, sid):
    igual = {'data': '2026-12-03', 'descricao': 'Continente', 'valor_original': 30, 'moeda': 'EUR'}
    r = sid.propoe({'area': 'despesas', 'tipo': 'inserir', 'linhas': [igual, {**igual, 'valor_original': 31}]})
    assert r['proposta']['botao'] == 'Inserir 1' and 'já existe igual' in r['proposta']['avisos'][0]


NOVAS = {
    'receitas': {'data': '2026-12-05', 'tipo_receita': 'Salário', 'valor_original': 1000, 'moeda_original': 'EUR', 'pagador_usr': 'usr1'},
    'planejamento': {'ano': 2027, 'tipo': 'despesa', 'categoria_nome': 'Mercado', 'moeda': 'EUR', 'valor_jan': 300, 'valor_fev': 250},
    'investimentos': {'tp_investimento': 'Ações', 'banco': 'XP', 'moeda': 'BRL', 'valor_investido_inicial': 5000},
    'reservas': {'tp_reserva': 'Poupança', 'banco': 'Itaú', 'moeda': 'BRL', 'valor_investido_inicial': 1000, 'data_inicio': '2026-01-02'},
    'trader': {'periodo': '2026-12', 'symbol': 'NQ', 'type': 'buy', 'open_price': 21000.125, 'gross_pl': -12.5},
    'impostos': {'mes_ano': '2026-12', 'tp_imposto': 'IVA', 'valor_imposto': 230, 'moeda_pagamento': 'EUR'},
    'emprestimos': {'tipo': 'emprestimo', 'beneficiario': 'João', 'valor_operacao': 200, 'moeda_emp': 'EUR', 'data_operacao': '2026-12-01'},
    'categorias_despesa': {'despesa': 'Viagens'}, 'categorias_receita': {'descricao': 'Bónus'}, 'contas': {'descricao': 'Revolut', 'moeda': 'EUR'},
    'tipos_investimento': {'descricao': 'ETF'}, 'tipos_imposto': {'tp_imposto': 'IRS', 'alq_imposto': 25},
}


@pytest.mark.parametrize('area', list(NOVAS))
def test_insere_altera_e_apaga_em_todas_as_areas(dados, sid, hermes, area):
    from modules.sid.tabelas import AREAS
    tabela = AREAS[area].tabela
    base = linhas(dados, tabela)
    sid.propoe({'area': area, 'tipo': 'inserir', 'linhas': [NOVAS[area]]})
    assert 'proposta' in sid.r, hermes.resultado()
    assert linhas(dados, tabela) == base
    inserida = sid.confirma()
    novo = next(t for i, t in linhas(dados, tabela).items() if i not in base)
    assert novo['user_email'] == A
    campo, valor = {'receitas': ('valor_original', 1100), 'planejamento': ('valor_mar', 99), 'investimentos': ('banco', 'Nu'),
                    'reservas': ('valor_investido_inicial', 2000), 'trader': ('gross_pl', 50), 'impostos': ('valor_imposto', 200),
                    'emprestimos': ('status', 'Quitado'), 'categorias_despesa': ('despesa', 'Férias'), 'contas': ('moeda', 'USD'),
                    'tipos_imposto': ('alq_imposto', 23)}.get(area, ('descricao', 'Outro nome'))
    sid.propoe({'area': area, 'tipo': 'alterar', 'ids': [novo['id']], 'valores': {campo: valor}})
    f = sid.confirma()
    assert linhas(dados, tabela)[novo['id']][campo] == valor
    sid.desfaz(f['operacao_id'])
    assert linhas(dados, tabela)[novo['id']] == novo
    r = sid.propoe({'area': area, 'tipo': 'apagar', 'ids': [novo['id']]})
    if area == 'contas':   # guarda dados de acesso
        assert 'proposta' not in r
        return
    f = sid.confirma()
    assert linhas(dados, tabela) == base
    sid.desfaz(f['operacao_id'])
    assert linhas(dados, tabela)[novo['id']] == novo
    assert 'repus' in sid.desfaz(inserida['operacao_id']).json['resposta']
    assert linhas(dados, tabela) == base


@pytest.mark.parametrize('tipo', ['investimentos', 'reservas'])
def test_evolucao_mensal(dados, sid, hermes, tipo):
    sid.propoe({'area': tipo, 'tipo': 'inserir', 'linhas': [NOVAS[tipo]]})
    sid.confirma()
    mes = {'posicao_id': 1, 'mes_referencia': '2026-12', 'valor_mercado': 5100.5, 'aporte_mes': 100}
    r = sid.propoe({'area': f'{tipo}_mensal', 'tipo': 'inserir', 'linhas': [mes]})
    assert r['proposta']['passos'][0]['exemplos'][0]['nome'] in ('Ações', 'Poupança'), r
    sid.confirma()
    t = linhas(dados, f'{tipo}_mensal')[1]
    assert (t['user_email'], round(t['valor_mercado'], 2)) == (A, 5100.5)
    if tipo == 'reservas':
        assert round(t['valor_mercado_eur'], 2) == 816.08 and round(t['cambio_eur'], 2) == 0.16
    # O mesmo mês não se duplica, e apagar a posição leva a evolução e traz de volta.
    assert 'proposta' not in sid.propoe({'area': f'{tipo}_mensal', 'tipo': 'inserir', 'linhas': [mes]})
    assert 'Já existe' in hermes.resultado()['erro']
    r = sid.propoe({'area': tipo, 'tipo': 'apagar', 'ids': [1]})
    assert any('evolução mensal' in a for a in r['proposta']['avisos'])
    dados.exec(f"INSERT INTO {tipo}_mensal (user_email, posicao_id, mes_referencia) VALUES (%s,1,'2027-01')", (A,))
    assert 'mudou entretanto' in sid.confirma()['resposta'] and len(linhas(dados, f'{tipo}_mensal')) == 2
    dados.exec(f"DELETE FROM {tipo}_mensal WHERE mes_referencia='2027-01'")
    sid.propoe({'area': tipo, 'tipo': 'apagar', 'ids': [1]})
    f = sid.confirma()
    assert linhas(dados, f'{tipo}_mensal') == {}
    sid.desfaz(f['operacao_id'])
    assert linhas(dados, f'{tipo}_mensal') == {1: t}


def test_receita_copiada_altera_se_na_despesa(dados, sid, hermes):
    dados.exec("INSERT INTO receitas_mensais (user_email, data, tipo_receita, valor_original, moeda_original, mes_referencia, despesa_mensal_id) "
               "VALUES (%s,'2026-12-01','Salário',10,'EUR','2026-12',3)", (A,))
    assert 'proposta' not in sid.propoe({'area': 'receitas', 'tipo': 'alterar', 'ids': [1], 'valores': {'valor_original': 5}})
    assert '"despesas", com o id 3' in hermes.resultado()['erro']


@pytest.mark.parametrize('op,erro', [
    ({'area': 'despesas', 'tipo': 'alterar', 'valores': {'comentarios': 'x'}}, 'todas'),
    ({'area': 'despesas', 'tipo': 'alterar', 'ids': [4], 'valores': {'comentarios': 'x'}}, 'não existem'),
    ({'area': 'despesas', 'tipo': 'alterar', 'ids': [1], 'valores': {'categoria_final': 'Inventada'}}, 'Mercado'),
    ({'area': 'despesas', 'tipo': 'alterar', 'ids': [1], 'valores': {'user_email': B}}, 'não existe'),
    ({'area': 'despesas', 'tipo': 'alterar', 'ids': [1], 'valores': {'valor_eur': 5}}, 'não se altera'),
    ({'area': 'despesas', 'tipo': 'alterar', 'ids': [1], 'valores': {'data': '31/02/2026'}}, 'não serve'),
    ({'area': 'despesas', 'tipo': 'alterar', 'ids': [1], 'valores': {'valor_original': 'muito'}}, 'número'),
    ({'area': 'despesas', 'tipo': 'inserir', 'linhas': [{'descricao': 'Café', 'valor_original': 1}]}, 'moeda'),
    ({'area': 'despesas', 'tipo': 'alterar', 'filtros': [{'campo': 'descricao', 'op': 'igual', 'valor': 'nada'}], 'valores': {'comentarios': 'x'}}, 'Nenhuma'),
    ({'area': 'users', 'tipo': 'apagar', 'todas': True}, 'não existe'),
    ({'area': 'contas', 'tipo': 'alterar', 'ids': [1], 'valores': {'senha': 'x'}}, 'não existe'),
    ({'area': 'investimentos_mensal', 'tipo': 'inserir', 'linhas': [{'posicao_id': 9, 'mes_referencia': '2026-12'}]}, 'não existe'),
    ({'area': 'despesas; DROP TABLE users', 'tipo': 'apagar', 'todas': True}, 'não existe'),
    ('lixo', 'objeto'), ({'area': ['x'], 'tipo': {}}, 'Não percebi'),
])
def test_erros_voltam_ao_agente_e_nada_muda(dados, sid, hermes, op, erro):
    antes = linhas(dados)
    r = sid.propoe(op)
    assert erro in hermes.resultado()['erro'] and 'proposta' not in r and linhas(dados) == antes


def test_corrige_se_depois_de_um_erro(dados, sid):
    mal = {'area': 'despesas', 'tipo': 'alterar', 'ids': [1], 'valores': {'categoria_final': 'Carro'}}
    r = sid.diz('arruma', usa('propor', operacoes=[mal]), usa('propor', operacoes=[{**mal, 'valores': {'categoria_final': 'Transporte'}}]), 'Preparei.')
    assert r['proposta']['passos'][0]['total'] == 1


def test_o_que_mudou_entretanto_fica(dados, sid):
    sid.propoe({'area': 'despesas', 'tipo': 'alterar', 'ids': [1, 2, 3], 'valores': {'comentarios': 'novo'}})
    dados.exec("UPDATE despesas_mensais SET comentarios='outro' WHERE id=1")
    dados.exec('DELETE FROM despesas_mensais WHERE id=2')
    f = sid.confirma()
    assert 'alterei 1 linha' in f['resposta'] and 'Não mexi em 2' in f['resposta']
    dados.exec("UPDATE despesas_mensais SET comentarios='depois' WHERE id=3")
    assert 'Não mexi em 1' in sid.desfaz(f['operacao_id']).json['resposta']
    assert linhas(dados)[3]['comentarios'] == 'depois'


# ── Consultar ────────────────────────────────────────────────────────────────

def consulta(sid, hermes, **args):
    sid.diz('vê', usa('consultar', **args), 'Pronto.')
    return hermes.resultado()


def test_consultas(dados, sid, hermes):
    dados.despesa(A, 'PADARIA PÃO', 'Mercado', valor=5, moeda='BRL', valor_eur=0.8)
    r = consulta(sid, hermes, area='despesas', filtros=[{'campo': 'descricao', 'op': 'contem', 'valor': 'pao'}], campos=['descricao'])
    assert r == {'total': 1, 'linhas': [{'id': 5, 'descricao': 'PADARIA PÃO'}]}
    # Moedas diferentes nunca se somam.
    r = consulta(sid, hermes, area='despesas', agrupar=['categoria_final'], medidas=['soma:valor_original', 'contar'])
    assert {(g['categoria_final'], g['moeda']): g['soma:valor_original'] for g in r['grupos']} == \
        {('Lazer', 'EUR'): 30, ('Mercado', 'EUR'): 30, ('Mercado', 'BRL'): 5}
    r = consulta(sid, hermes, area='despesas', agrupar=['data:mes'], medidas=['soma:valor_eur'])
    assert [(g['data:mes'], g['soma:valor_eur']) for g in r['grupos']] == [('2026-11', 10), ('2026-12', 50.8)]
    r = consulta(sid, hermes, area='despesas', filtros=[{'campo': 'data', 'op': 'entre', 'valor': ['01/12/2026', '31/12/2026']},
                                                        {'campo': 'valor_original', 'op': 'maior', 'valor': 5}], ordenar='-valor_original')
    assert [t['id'] for t in r['linhas']] == [3, 2]
    r = consulta(sid, hermes, area='despesas', limite=1, saltar=1)
    assert len(r['linhas']) == 1 and 'saltar' in r['aviso']
    assert 'Campos' in consulta(sid, hermes, area='despesas', filtros=[{'campo': 'valor', 'valor': 1}])['erro']
    assert 'gravado' not in str(consulta(sid, hermes, area='planejamento'))


def test_resumo_da_os_numeros_da_tela(dados, sid, hermes):
    dados.exec("INSERT INTO budget_items (user_email, ano, tipo, categoria_nome, moeda, valor_dez) VALUES (%s,2026,'despesa','Mercado','EUR',100)", (A,))
    sid.diz('ainda tenho folga?', usa('resumo', tela='planejamento', mes='2026-12', nome='Mercado'), 'Sim.')
    assert '30,00' in str(hermes.resultado()) and '100,00' in str(hermes.resultado())


# ── O que nunca sai, e o que é dos outros ────────────────────────────────────

def test_o_que_nunca_sai(dados, sid, hermes):
    dados.exec("UPDATE cad_contas SET agencia='0001-9', conta='12345-6', senha='Palavra!9', dados_acesso='ana.login' WHERE descricao='Itaú'")
    dados.exec("UPDATE despesas_mensais SET descricao='PIX 12345-6 IBAN PT50000201231234567890154', comentarios='nif 123456789 senha Palavra!9' WHERE id=1")
    sid.diz('vê a conta PT50 0002 0123 1234 5678 9015 4 de ana@x.pt, em 30/12/2026 por 1.234.567,89',
            usa('consultar', area='contas'), usa('consultar', area='despesas'), 'A conta é [oculto-1].')
    enviado = hermes.enviado()
    for proibido in ('0001-9', '12345-6', 'Palavra', 'ana.login', 'PT50', '123456789', 'ana@x.pt', A, B, 'UBER TRIP 3', 'senha"', 'dados_acesso'):
        assert proibido not in enviado, proibido
    assert '30/12/2026' in enviado and '1.234.567,89' in enviado and 'CONTINENTE' in enviado
    assert sid.r['resposta'].startswith('A conta é ') and '[oculto' not in sid.r['resposta']
    assert 'Palavra' not in str(dados.todos('SELECT mensagens, estado FROM sid_conversas'))


def test_codigo_escondido_volta_verdadeiro_ao_gravar(dados, sid):
    sid.diz('põe o iban PT50000201231234567890154 no comentário do continente', usa('propor', operacoes=[
        {'area': 'despesas', 'tipo': 'alterar', 'ids': [3], 'valores': {'comentarios': {'acrescentar': '[oculto-1]'}}}]), 'Preparei.')
    sid.confirma()
    assert linhas(dados)[3]['comentarios'] == 'meu PT50000201231234567890154'


def test_conversas_e_propostas_sao_de_cada_um(dados, sid, cliente, hermes):
    sid.propoe({'area': 'despesas', 'tipo': 'apagar', 'todas': True}, texto='segredo do A')
    outro = Conversa(cliente(B), hermes)
    outro.id, outro.r = sid.id, sid.r
    assert 'já não está de pé' in outro.confirma()['resposta']
    outro.c.post('/api/sid/limpar', json={'conversa': sid.id})
    r = outro.diz('olá', usa('consultar', area='despesas'), 'oi')
    assert r['conversa'] != sid.id and 'segredo' not in json.dumps(hermes.pedidos[-1][1]['json'])
    assert [t['descricao'] for t in hermes.resultado()['linhas']] == ['UBER TRIP 3']
    f = sid.confirma()
    assert len(linhas(dados)) == 1 and outro.desfaz(f['operacao_id']).status_code == 404


def test_posicao_de_outro_nao_se_usa(dados, sid, hermes):
    dados.exec("INSERT INTO investimentos_posicoes (user_email, banco, tp_investimento, moeda) VALUES (%s,'X','Y','EUR')", (B,))
    sid.propoe({'area': 'investimentos_mensal', 'tipo': 'inserir', 'linhas': [{'posicao_id': 1, 'mes_referencia': '2026-12'}]})
    assert 'não existe' in hermes.resultado()['erro']


@pytest.mark.parametrize('rota', ['confirmar', 'cancelar', 'planilha', 'limpar', 'desfazer_operacao/1'])
def test_exige_login(app, db, rota):
    assert app.test_client().post(f'/api/sid/{rota}', json={}).status_code == 401


# ── Extrato aberto ───────────────────────────────────────────────────────────

def lanc(i, descricao, **k):
    return {'id': i, 'data': '2026-12-01', 'descricao': descricao, 'valor_original': 10.0, 'moeda': 'BRL', 'cambio': 0.16,
            'valor_eur': 1.6, 'pag1': 10.0, 'pag2': 0, 'categoria': 'Não Categorizado', 'origem': 'nenhuma', 'sugestao': None,
            'periodo': '2026-12', 'conta_bancaria': 'Itaú', **k}


def test_extrato_aberto(dados, sid, hermes):
    extrato = [lanc('a', 'UBER X', sugestao='Transporte'), lanc('b', 'LIDL'), lanc('c', 'TAXA')]
    r = sid.propoe({'area': 'extrato', 'tipo': 'alterar', 'filtros': [{'campo': 'sugestao', 'op': 'nao_vazio'}], 'valores': {'categoria': {'copiar': 'sugestao'}}},
                   {'area': 'extrato', 'tipo': 'alterar', 'ids': ['b'], 'valores': {'moeda': 'EUR', 'valor_original': 20}},
                   {'area': 'extrato', 'tipo': 'apagar', 'ids': ['c']}, linhas=extrato)
    assert r['proposta']['botao'] == 'Confirmar 3 mudanças'
    f = sid.confirma()['extrato']
    assert f['retirar'] == ['c'] and f['mudar'][0] == {'id': 'a', 'categoria': 'Transporte', 'sugestao': None, 'mudou': True,
                                                       'origem': 'escolha', 'receita': False}
    assert {k: f['mudar'][1][k] for k in ('id', 'moeda', 'cambio', 'valor_eur', 'pag1')} == {'id': 'b', 'moeda': 'EUR', 'cambio': 1.0, 'valor_eur': 20, 'pag1': 20}
    assert sid.diz('grava', usa('gravar_extrato'), 'Vou pedir para confirmar.', linhas=extrato)['acao'] == 'gravar'
    sid.diz('grava', usa('gravar_extrato'), 'Não há extrato.')
    assert 'acao' not in sid.r


def test_desfazer_pela_conversa(dados, sid):
    sid.propoe({'area': 'despesas', 'tipo': 'alterar', 'ids': [1, 2], 'valores': {'comentarios': 'x'}})
    f = sid.confirma()
    r = sid.diz('desfaz isso', usa('desfazer'), 'Vou desfazer.')
    assert (r['acao'], r['operacao_id'], r['o_que']) == ('desfazer', f['operacao_id'], 'Desfaço a alteração de 2 linhas em Despesas Mensais')


# ── Planilha ─────────────────────────────────────────────────────────────────

CSV = ('Data;Descrição;Categoria;Valor\n03/12/2026;Continente;Mercado;35,50\n03/12/2026;Uber Trip 2;Lazer;20,00\n'
       '05/11/2026;Uber Trip 1;Transporte;10,00\n09/12/2026;Nova loja;Lazer;8,00\nTotal;;;73,50\n')


def anexar(sid, conteudo, nome='ajuste.csv'):
    r = sid.c.post('/api/sid/planilha', data={'arquivo': (io.BytesIO(conteudo), nome), 'conversa': sid.id or ''})
    if r.status_code == 200 and r.json.get('conversa'):
        sid.id = r.json['conversa']
    return r


def test_ajuste_por_planilha(dados, sid, hermes):
    r = anexar(sid, CSV.encode())
    assert r.json['linhas'] == 6
    cruza = dict(area='despesas', folha=0, primeira=1, chave={'data': 'A', 'descricao': 'B'}, campos={'valor_original': 'D', 'categoria_final': 'C'})
    r = sid.diz('acerta as despesas por esta planilha', usa('consultar', area='planilha'), usa('cruzar_planilha', **cruza), 'Preparei as diferenças.')
    assert 'Nova loja' in hermes.enviado()
    p = r['proposta']
    assert p['passos'][0]['titulo'] == 'Alterar 2 linhas em Despesas Mensais'
    assert '1 linha já está igual.' in p['avisos'] and 'linha da planilha não existe no MyFinance (linha 5).' in ' '.join(p['avisos'])
    assert '1 linha da planilha não se leu (linha 6).' in p['avisos']
    sid.confirma()
    t = linhas(dados)
    assert t[3]['valor_original'] == 35.5 and t[1]['categoria_final'] == 'Transporte' and len(t) == 4
    # Com inserir_novas, a que falta entra, com a marca da SID.
    sid.diz('e insere a que falta', usa('cruzar_planilha', **cruza, ultima=4, inserir_novas=True, fixos={'moeda': 'EUR'}), 'Preparei.')
    assert sid.r['proposta']['botao'] == 'Inserir 1'
    sid.confirma()
    nova = linhas(dados)[5]
    assert (nova['descricao'], nova['data'], nova['valor_original'], nova['comentarios']) == ('Nova loja', '2026-12-09', 8, 'SID-311226')


def test_planilha_de_planejamento_em_excel(dados, sid):
    import openpyxl
    livro = openpyxl.Workbook()
    livro.active.append(['Categoria', 'Jan', 'Fev'])
    livro.active.append(['Mercado', 300, 310.5])
    livro.active.append(['Lazer', 80, 90])
    f = io.BytesIO()
    livro.save(f)
    dados.exec("INSERT INTO budget_items (user_email, ano, tipo, categoria_nome, moeda, valor_jan) VALUES (%s,2027,'despesa','Mercado','EUR',100)", (A,))
    assert anexar(sid, f.getvalue(), 'plano.xlsx').status_code == 200
    r = sid.diz('usa isto para 2027', usa('cruzar_planilha', area='planejamento', chave={'categoria_nome': 'A'}, campos={'valor_jan': 'B', 'valor_fev': 'C'},
                                          fixos={'ano': 2027, 'tipo': 'despesa', 'moeda': 'EUR'}, inserir_novas=True), 'Preparei.')
    assert r['proposta']['botao'] == 'Confirmar 2 mudanças'
    sid.confirma()
    assert [(t['categoria_nome'], t['valor_jan'], t['valor_fev'], t['ano']) for t in linhas(dados, 'budget_items').values()] == \
        [('Mercado', 300, 310.5, 2027), ('Lazer', 80, 90, 2027)]


def test_planilha_de_duas_colunas(dados, sid, hermes):
    dados.exec("INSERT INTO budget_items (user_email, ano, tipo, categoria_nome, moeda, valor_nov) VALUES (%s,2026,'despesa','Mercado','EUR',400)", (A,))
    assert anexar(sid, 'Categoria;Novembro\nMercado;450,00\nOutra;3,00\n'.encode()).json['linhas'] == 3
    r = sid.diz('compara', usa('cruzar_planilha', area='planejamento', chave={'categoria_nome': 'A'}, campos={'valor_nov': 'B'}), 'Preparei.')
    assert r['proposta']['botao'] == 'Alterar 1'
    assert r['proposta']['avisos'] == ['1 linha da planilha não existe no MyFinance (linha 3).']


def test_planilha_ma(dados, sid, hermes):
    assert anexar(sid, b'').status_code == 400
    assert 'Excel ou CSV' in anexar(sid, _png()).json['error']
    anexar(sid, CSV.encode())
    sid.diz('cruza', usa('cruzar_planilha', area='despesas', chave={'descricao': 'Z'}, campos={'valor_original': 'D'}), 'Não deu.')
    assert 'coluna "Z" não existe' in hermes.resultado()['erro']
    sid.diz('cruza', usa('cruzar_planilha', area='despesas', chave={'descricao': 'B'}, campos={'valor_original': 'B'}), 'Não deu.')
    assert 'não se leram' in hermes.resultado()['erro'] and 'proposta' not in sid.r


def _png():
    from PIL import Image
    f = io.BytesIO()
    Image.new('RGB', (20, 20), 'white').save(f, 'PNG')
    return f.getvalue()


# ── Quando o Hermes falha ────────────────────────────────────────────────────

@pytest.mark.parametrize('falha,texto', [('tempo', 'demorou demais'), (401, 'código 401'), (503, 'código 503'), ('ligacao', 'não consegui ligar')])
def test_diz_porque_o_agente_falhou(dados, sid, hermes, caplog, falha, texto):
    import requests
    erro = {'tempo': requests.ReadTimeout(), 'ligacao': requests.ConnectionError('https://agente.exemplo/segredo')}.get(falha, falha)
    r = sid.diz('faz a tua magia', erro)
    assert texto in r['resposta'] and 'Nada foi alterado' in r['resposta'] and r['falhou']
    assert 'segredo' not in caplog.text and 'chave-de-teste' not in caplog.text
    # Um pedido simples ainda se resolve no app, e pergunta antes de mudar.
    r = sid.diz('Uber é Transporte', erro)
    assert r['confirmar']['total'] == 2 and texto in r['resposta']
    assert sid.diz('tenta de novo', 'Agora sim.')['resposta'] == 'Agora sim.'
    assert 'faz a tua magia' in hermes.pedidos[-1][1]['json']['messages'][1]['content']


def test_resposta_vazia_ou_json_partido_tem_outra_oportunidade(dados, sid):
    assert sid.diz('olá', '', '{"ferramenta": "consultar", "args": {', 'Olá!')['resposta'] == 'Olá!'
    assert 'não chegou a responder' in sid.diz('magia', '', '', '')['resposta']


def test_ferramenta_com_conversa_a_volta(dados, sid, hermes):
    r = sid.diz('quantas?', 'Vou ver {isto}:\n```json\n' + json.dumps(usa('consultar', area='despesas', medidas=['contar'])) + '\n```\nJá digo.', 'São 3.')
    assert r['resposta'] == 'São 3.' and hermes.resultado()['total'] == 3


def test_pedido_comprido_continua_noutra_ida(dados, sid, hermes, monkeypatch):
    import modules.sid.agente as a
    relogio = [0.0]
    monkeypatch.setattr(a.time, 'monotonic', lambda: relogio[0])

    def lento(resposta):
        def f():
            relogio[0] += 45
            return json.dumps(resposta) if isinstance(resposta, dict) else resposta
        return f
    op = {'area': 'despesas', 'tipo': 'alterar', 'ids': [1], 'valores': {'comentarios': 'x'}}
    r = sid.diz('faz', lento(usa('propor', operacoes=[op])), lento('Preparei.'))
    assert r == {'conversa': sid.id, 'continuar': True}
    r = sid.c.post('/api/sid/mensagem', json={'continuar': True, 'conversa': sid.id, 'hoje': HOJE}).json
    assert r['resposta'] == 'Preparei.' and r['proposta']['passos'][0]['total'] == 1


def test_nao_anda_as_voltas_para_sempre(dados, sid, hermes):
    r = sid.diz('faz', *[usa('consultar', area='despesas')] * 50)
    assert 'comprido demais' in r['resposta'] and len(hermes.pedidos) == 20


def test_conversa_longa_cabe(dados, sid, hermes):
    for i in range(30):
        dados.despesa(A, 'X' * 150 + str(i), valor=i + 1, data='2026-12-09')
    for _ in range(12):
        sid.diz('vê tudo ' + 'z' * 3000, usa('consultar', area='despesas', limite=200), 'Visto.')
    mensagens = hermes.pedidos[-1][1]['json']['messages']
    assert sum(len(m['content']) for m in mensagens[1:]) < 90_000 and mensagens[1]['role'] == 'user'
    assert all(a['role'] != b['role'] for a, b in zip(mensagens, mensagens[1:]))


def test_limpar_apaga_a_conversa(dados, sid, hermes):
    sid.diz('olá', 'Olá.')
    sid.c.post('/api/sid/limpar', json={'conversa': sid.id})
    assert dados.valor('SELECT COUNT(*) FROM sid_conversas') == 0


def test_erro_do_modelo_nao_e_uma_resposta(sid):
    """O Hermes manda 200 com o erro do modelo no lugar da resposta."""
    r = sid.diz('faz um poema', [{
        'choices': [{'message': {'content': 'Provider said: HTTP 400: model is not supported'}, 'finish_reason': 'error'}],
        'hermes': {'completed': False, 'failed': True, 'error': 'HTTP 400: model is not supported'}}])
    assert 'Provider said' not in r['resposta']
    assert 'o modelo de IA dele deu erro' in r['resposta']
