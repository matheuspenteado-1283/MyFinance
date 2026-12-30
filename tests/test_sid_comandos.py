import datetime

import pytest

from modules.sid.comandos import interpretar
from modules.sid.operacoes import OperacaoInvalida, alterar, confirmar_sugestoes, filtrar, validar

CTX = {'despesas': ['Mercado', 'Saúde', 'Transporte', 'Lazer', 'Gastos Casa', 'Férias / Viagens'],
       'receitas': ['Salário'], 'contas': ['Itaú', 'Novo Banco'], 'pagadores': ['Ana', 'Rui']}
HOJE = datetime.date(2026, 12, 30)


def op(frase):
    o = interpretar(frase, CTX, HOJE)
    return o and (o.get('filtro'), o.get('mudar')) if o and o['acao'] == 'alterar' else o


@pytest.mark.parametrize('frase,filtro,mudar', [
    ('Tudo que for Uber é Transporte', {'texto': 'uber'}, {'categoria': 'Transporte'}),
    ('muda Uber para transporte', {'texto': 'uber'}, {'categoria': 'Transporte'}),
    ('Coloca os lançamentos com Continente em Mercado', {'texto': 'continente'}, {'categoria': 'Mercado'}),
    ('categoriza Farmácia São João como saude.', {'texto': 'farmacia sao joao'}, {'categoria': 'Saúde'}),
    ('Uber e Bolt são Transporte', {'texto': 'uber e bolt'}, {'categoria': 'Transporte'}),
    ('coloque Uber em Transporte', {'texto': 'uber'}, {'categoria': 'Transporte'}),
    ('troque a moeda de tudo para BRL', {'todos': True}, {'moeda': 'BRL'}),
    ('Netflix = Lazer', {'texto': 'netflix'}, {'categoria': 'Lazer'}),
    ('Posto de gasolina é transporte', {'texto': 'posto de gasolina'}, {'categoria': 'Transporte'}),
    ('troca a categoria Lazer para Férias / Viagens', {'categoria': 'Lazer'}, {'categoria': 'Férias / Viagens'}),
    ('Decathlon é viagens', {'texto': 'decathlon'}, {'categoria': 'Férias / Viagens'}),
    ('os não categorizados são Gastos Casa', {'sem_categoria': True}, {'categoria': 'Gastos Casa'}),
    ('a moeda é euro', {'todos': True}, {'moeda': 'EUR'}),
    ('muda a moeda de tudo para BRL', {'todos': True}, {'moeda': 'BRL'}),
    ('Uber em reais', {'texto': 'uber'}, {'moeda': 'BRL'}),
    ('coloca tudo na conta Itaú', {'todos': True}, {'conta': 'Itaú'}),
    ('lança tudo em novembro', {'todos': True}, {'mes': '2026-11'}),
    ('muda o período para 01/2026', {'todos': True}, {'mes': '2026-01'}),
    ('divide tudo 50/50', {'todos': True}, {'divisao': 50}),
    ('divide Uber meio a meio', {'texto': 'uber'}, {'divisao': 50}),
    ('mercado 60/40', {'texto': 'mercado'}, {'divisao': 60}),
    ('tudo 100% Rui', {'todos': True}, {'divisao': 0}),
    ('Uber de novembro é Lazer', {'texto': 'uber', 'mes': '2026-11'}, {'categoria': 'Lazer'}),
    ('Amazon acima de 50 é Lazer', {'texto': 'amazon', 'valor_min': 50.0}, {'categoria': 'Lazer'}),
    ('marca as entradas como receita', {'entradas': True}, {'receita': True}),
    ('muda "conta de luz" para Gastos Casa', {'texto': 'conta de luz'}, {'categoria': 'Gastos Casa'}),
    ('muda para Transporte', {}, {'categoria': 'Transporte'}),
])
def test_alteracoes(frase, filtro, mudar):
    assert op(frase) == (filtro, mudar)


@pytest.mark.parametrize('frase,acao', [
    ('grava', 'gravar'), ('Pode salvar tudo!', 'gravar'), ('desfaz', 'desfazer'),
    ('confirma as sugestões', 'confirmar_sugestoes'), ('aceitar todas as sugestões', 'confirmar_sugestoes')])
def test_acoes(frase, acao):
    assert op(frase)['acao'] == acao


def test_excluir():
    assert op('apaga os lançamentos com Saldo anterior') == \
        {'acao': 'excluir', 'filtro': {'texto': 'saldo anterior'}}
    assert op('apaga') is None


@pytest.mark.parametrize('frase', ['', 'olá', 'quanto gastei este mês?', 'Uber é Astronomia',
                                   'troca a categoria Inexistente para Lazer', 'bom dia SID'])
def test_nao_inventa(frase):
    assert op(frase) is None


def test_validar_recusa_o_que_nao_e_do_usuario():
    for ruim in ({'acao': 'apagar_banco'}, 'x', None,
                 {'acao': 'alterar', 'filtro': {}, 'mudar': {'categoria': 'Lazer'}},
                 {'acao': 'alterar', 'filtro': {'todos': True}, 'mudar': {}},
                 {'acao': 'alterar', 'filtro': {'todos': True}, 'mudar': {'categoria': 'Astronomia'}},
                 {'acao': 'alterar', 'filtro': {'todos': True}, 'mudar': {'conta': 'Outra'}},
                 {'acao': 'alterar', 'filtro': {'todos': True}, 'mudar': {'moeda': 'XXX'}},
                 {'acao': 'alterar', 'filtro': {'todos': True}, 'mudar': {'divisao': 140}},
                 {'acao': 'alterar', 'filtro': {'todos': True}, 'mudar': {'user_email': 'b@t.pt'}},
                 {'acao': 'alterar', 'filtro': ['x'], 'mudar': {'categoria': 'Lazer'}}):
        with pytest.raises(OperacaoInvalida):
            validar(ruim, CTX)


def lanc(descricao='UBER TRIP', **k):
    return {'id': descricao, 'data': '2026-12-01', 'descricao': descricao, 'valor_original': 10.01, 'moeda': 'BRL',
            'cambio': 0.16, 'valor_eur': 1.6, 'pag1': 10.01, 'pag2': 0, 'categoria': 'Não Categorizado',
            'periodo': '2026-12', 'is_debit': True, **k}


def test_filtro_por_texto():
    linhas = [lanc('UBER *TRIP'), lanc('BOLT'), lanc('HUBERT CAFE'), lanc('PÃO E QUEIJO')]
    assert [t['id'] for t in filtrar(linhas, {'texto': 'uber'})] == ['UBER *TRIP']
    assert [t['id'] for t in filtrar(linhas, {'texto': 'uber e bolt'})] == ['UBER *TRIP', 'BOLT']
    assert [t['id'] for t in filtrar(linhas, {'texto': 'pao e queijo'})] == ['PÃO E QUEIJO']


def test_alterar_mantem_valor_original(monkeypatch):
    import modules.sid.operacoes as m
    monkeypatch.setattr(m, 'cotacao_ou_none', lambda d, de: {'EUR': 1.0}.get(de))
    t = lanc()
    alterar([t], {'moeda': 'EUR', 'divisao': 50}, CTX)
    assert (t['valor_original'], t['moeda'], t['valor_eur'], t['pag1'] + t['pag2']) == (10.01, 'EUR', 10.01, 10.01)
    alterar([t], {'moeda': 'USD'}, CTX)
    assert (t['valor_original'], t['cambio'], t['valor_eur']) == (10.01, None, None)


def test_categoria_de_receita_marca_receita():
    t = lanc('EMPRESA')
    alterar([t], {'categoria': 'Salário'}, CTX, {'texto': 'empresa'})
    assert t['receita'] is True and t['regra'] == 'empresa'
    alterar([t], {'receita': False}, CTX)
    assert t['categoria'] == 'Não Categorizado'


def test_confirmar_sugestoes_so_as_validas():
    linhas = [lanc('A', sugestao='Mercado'), lanc('B', sugestao='Astronomia'), lanc('C', sugestao=None)]
    assert [t['id'] for t in confirmar_sugestoes(linhas, CTX)] == ['A']


TODOS = {'todos': True}


def pedido(frase):
    return interpretar(frase, CTX, HOJE)


@pytest.mark.parametrize('frase,filtro,comentario', [
    ('muda os Comentários para SID-301226', TODOS, 'SID-301226'),
    ('mudar os Comentários e Colocar SID-301226', TODOS, 'SID-301226'),
    ('Coloca SID-301226 nos comentários', TODOS, 'SID-301226'),
    ('coloque SID-301226 no campo comentários de todos os lançamentos', TODOS, 'SID-301226'),
    ('coloca o comentário SID-301226 em tudo', TODOS, 'SID-301226'),
    ('Comentário: SID-301226', TODOS, 'SID-301226'),
    ('põe "Viagem a Roma" no comentário', TODOS, 'Viagem a Roma'),
    ('muda os comentários para Viagem em família em todos os lançamentos', TODOS, 'Viagem em família'),
    ('coloca SID-301226 nos comentários da Uber', {'texto': 'uber'}, 'SID-301226'),
    ('muda o comentário da Uber para SID-301226', {'texto': 'uber'}, 'SID-301226'),
    ('coloca o comentário SID-301226 em tudo que for Uber', {'texto': 'uber'}, 'SID-301226'),
    ('muda os comentários dos lançamentos de 11/2026 para Férias', {'mes': '2026-11'}, 'Férias'),
    ('o comentário é Jantar com amigos', TODOS, 'Jantar com amigos'),
    ('muda o comentário da Uber para Viagem para Roma', {'texto': 'uber'}, 'Viagem para Roma'),
    ('coloca SID-1 nos comentários dos lançamentos da categoria Lazer', {'categoria': 'Lazer'}, 'SID-1'),
    ('coloca "jantar e conta do hotel" nos comentários', TODOS, 'jantar e conta do hotel'),
    ('preenche os comentários com Reembolso ACME', TODOS, 'Reembolso ACME'),
    ('apaga os comentários', TODOS, ''),
    ('limpa os comentários da Uber', {'texto': 'uber'}, ''),
])
def test_comentarios(frase, filtro, comentario):
    assert pedido(frase) == {'acao': 'alterar', 'filtro': filtro, 'mudar': {'comentario': comentario}}


@pytest.mark.parametrize('frase', [
    'muda os comentários', 'o comentário da Uber', 'Uber é Transporte e coloca o comentário X',
    'coloca o comentário Viagem em família e muda a categoria para Transporte'])
def test_comentario_em_duvida_segue_para_o_hermes(frase):
    assert pedido(frase) is None


def test_comentario_vazio_so_vale_sozinho():
    # Um campo vazio a mais na resposta do Hermes não pode apagar comentários.
    op = {'acao': 'alterar', 'filtro': TODOS, 'mudar': {'categoria': 'Transporte', 'comentario': ''}}
    assert validar(op, CTX)['mudar'] == {'categoria': 'Transporte'}
