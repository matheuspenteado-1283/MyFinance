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


@pytest.mark.parametrize('frase', ['', 'olá', 'Uber é Astronomia',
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


@pytest.mark.parametrize('frase,filtro,medida,por', [
    ('Quais lançamentos foram feitos hoje?', {'de': '2026-12-30', 'ate': '2026-12-30'}, 'lista', None),
    ('quais lançamentos foram gravados hoje', {'gravado_de': '2026-12-30', 'gravado_ate': '2026-12-30'}, 'lista', None),
    ('Quanto gastei em Transporte em novembro?', {'categoria': 'Transporte', 'mes': '2026-11', 'tipo': 'despesa'}, 'total', None),
    ('quanto gastei com Uber este mês', {'texto': 'uber', 'mes': '2026-12', 'tipo': 'despesa'}, 'total', None),
    ('quanto gastei ontem?', {'de': '2026-12-29', 'ate': '2026-12-29', 'tipo': 'despesa'}, 'total', None),
    ('quanto gastei no mês passado por categoria?', {'mes': '2026-11', 'tipo': 'despesa'}, 'total', 'categoria'),
    ('quanto gastei por mês em 2026', {'ano': '2026', 'tipo': 'despesa'}, 'total', 'mes'),
    ('onde gastei mais este mês?', {'mes': '2026-12', 'tipo': 'despesa'}, 'total', 'categoria'),
    ('quantos lançamentos estão sem categoria?', {'sem_categoria': True}, 'quantidade', None),
    ('quais foram as maiores despesas de novembro', {'mes': '2026-11', 'tipo': 'despesa'}, 'maiores', None),
    ('qual foi a despesa mais cara do ano passado?', {'ano': '2025', 'tipo': 'despesa'}, 'maiores', None),
    ('quanto recebi este ano?', {'ano': '2026', 'tipo': 'receita'}, 'total', None),
    ('mostra os lançamentos da conta Itaú nos últimos 7 dias', {'conta': 'Itaú', 'de': '2026-12-24', 'ate': '2026-12-30'}, 'lista', None),
    ('quais lançamentos têm o comentário SID-301226?', {'texto': 'sid-301226'}, 'lista', None),
    ('lista as despesas acima de 100', {'valor_min': 100.0, 'tipo': 'despesa'}, 'lista', None),
    ('quais compras fiz no dia 05/12/2026', {'de': '2026-12-05', 'ate': '2026-12-05', 'tipo': 'despesa'}, 'lista', None),
    ('gastos de 01/12/2026 a 15/12/2026', {'de': '2026-12-01', 'ate': '2026-12-15', 'tipo': 'despesa'}, 'lista', None),
    ('o que eu gastei hoje?', {'de': '2026-12-30', 'ate': '2026-12-30', 'tipo': 'despesa'}, 'lista', None),
    ('Quanto eu já gastei esse mês?', {'mes': '2026-12', 'tipo': 'despesa'}, 'total', None),
    ('quanto gastei essa semana', {'de': '2026-12-28', 'ate': '2026-12-30', 'tipo': 'despesa'}, 'total', None),
    ('quais lançamentos o agente gravou hoje?', {'gravado_de': '2026-12-30', 'gravado_ate': '2026-12-30'}, 'lista', None),
    ('qual é a minha renda este mês?', {'mes': '2026-12', 'tipo': 'receita'}, 'lista', None),
    ('lançamentos de hoje', {'de': '2026-12-30', 'ate': '2026-12-30'}, 'lista', None),
    ('quais lançamentos existem?', {'todos': True}, 'lista', None),
])
def test_perguntas(frase, filtro, medida, por):
    assert pedido(frase) == {'acao': 'consultar', 'filtro': filtro, 'medida': medida, 'por': por}
    validar(pedido(frase), CTX)


@pytest.mark.parametrize('frase,texto', [
    ('Você não consulta os dados?', 'Consulto'), ('o que você sabe fazer?', 'Consulto'),
    ('gasto médio por mês', 'médias'), ('tem algum lançamento duplicado?', 'repetidos'),
    ('qual a cotação do euro hoje?', 'cotações'), ('quanto gastou o Rui?', 'por pessoa')])
def test_diz_o_que_sabe_e_o_que_nao_sabe(frase, texto):
    o = pedido(frase)
    assert o['acao'] == 'conversa' and texto in o['resposta']


def test_correcao_por_dia():
    assert pedido('muda os comentários dos lançamentos gravados hoje para SID-1') == {
        'acao': 'alterar', 'mudar': {'comentario': 'SID-1'},
        'filtro': {'gravado_de': '2026-12-30', 'gravado_ate': '2026-12-30'}}


@pytest.mark.parametrize('campo,valor', [('de', 'hoje'), ('ate', '2026-13-01'), ('ano', '26'), ('gravado_de', 5)])
def test_datas_invalidas_sao_recusadas(campo, valor):
    with pytest.raises(OperacaoInvalida):
        validar({'acao': 'consultar', 'filtro': {campo: valor}}, CTX)


@pytest.mark.parametrize('frase,novo', [
    ('gastei 25 euros no almoço hoje', {'descricao': 'Almoço', 'valor': 25.0, 'moeda': 'EUR', 'data': '2026-12-30'}),
    ('Lança R$ 1.234,56 de Aluguel na conta Itaú', {'descricao': 'Aluguel', 'valor': 1234.56, 'moeda': 'BRL', 'conta': 'Itaú'}),
    ('lança uma despesa de 12,50€ de táxi ontem na categoria Transporte',
     {'descricao': 'Táxi', 'valor': 12.5, 'moeda': 'EUR', 'data': '2026-12-29', 'categoria': 'Transporte'}),
    ('paguei 40 euros de gasolina em 05/12/2026', {'descricao': 'Gasolina', 'valor': 40.0, 'moeda': 'EUR', 'data': '2026-12-05'}),
    ('adiciona Jantar com a Ana 30 eur dia 05/12', {'descricao': 'Jantar com a Ana', 'valor': 30.0, 'moeda': 'EUR', 'data': '2026-12-05'}),
    ('gastei 25 euros em Mercado', {'descricao': 'Mercado', 'valor': 25.0, 'moeda': 'EUR', 'categoria': 'Mercado'}),
    ('recebi 3.000 euros de Consultoria', {'descricao': 'Consultoria', 'valor': 3000.0, 'moeda': 'EUR', 'receita': True}),
    ('gastei 18 no cinema', {'descricao': 'Cinema', 'valor': 18.0}),
    ('lança 25 euros de almoço com comentário Reunião ACME',
     {'descricao': 'Almoço', 'valor': 25.0, 'moeda': 'EUR', 'comentario': 'Reunião ACME'}),
])
def test_lancamentos_novos(frase, novo):
    assert pedido(frase) == {'acao': 'lancar', 'lancamento': {'receita': False, **novo}}


@pytest.mark.parametrize('frase,acao', [
    ('lança tudo em 11/2026', 'alterar'), ('lança Uber acima de 50 em 11/2026', 'alterar'),
    ('quanto gastei com 25 de abril?', 'consultar'), ('adiciona o comentário Viagem 25 em tudo', 'alterar')])
def test_nao_confunde_com_lancamento_novo(frase, acao):
    assert pedido(frase)['acao'] == acao


# ── O resto do app ──────────────────────────────────────────────────────────

@pytest.mark.parametrize('frase, area, filtro, extra', [
    ('Quanto falta para o meu orçamento de Mercado?', 'planejamento', {'texto': 'mercado'}, {}),
    ('quanto posso gastar ainda em mercado no orçamento deste mês?', 'planejamento',
     {'texto': 'mercado', 'mes': '2026-12', 'tipo': 'despesa'}, {}),
    ('estou dentro do orçamento em novembro?', 'planejamento', {'mes': '2026-11'}, {}),
    ('receitas previstas para 2026', 'planejamento', {'ano': '2026', 'tipo': 'receita'}, {}),
    ('Quanto tenho investido?', 'investimentos', {}, {}),
    ('quanto tenho investido em CDB no Itaú?', 'investimentos', {'texto': 'cdb itau'}, {}),
    ('como anda a minha carteira?', 'investimentos', {}, {}),
    ('investimentos por banco', 'investimentos', {}, {'por': 'conta'}),
    ('quanto tenho em reservas?', 'reservas', {}, {}),
    ('Qual foi o meu resultado este mês?', 'trader', {'mes': '2026-12'}, {}),
    ('quanto perdi em EURUSD no trader?', 'trader', {'texto': 'eurusd'}, {}),
    ('Quanto paguei de impostos este ano?', 'impostos', {'ano': '2026'}, {'pagos': True}),
    ('quais os impostos de 11/2026?', 'impostos', {'mes': '2026-11'}, {}),
    ('qual a alíquota do IVA?', 'aliquotas', {'texto': 'iva'}, {}),
    ('quanto o João me deve?', 'emprestimos', {'texto': 'joao'}, {}),
    ('quais são os meus empréstimos?', 'emprestimos', {}, {}),
    ('qual é o meu saldo este mês?', 'saldo', {'mes': '2026-12'}, {}),
    ('saldo de 2026', 'saldo', {'ano': '2026'}, {}),
    ('saldo em novembro', 'saldo', {'mes': '2026-11'}, {}),
    ('qual é o meu patrimônio?', 'patrimonio', {}, {}),
    ('Quais são as minhas contas e categorias?', 'cadastros', {}, {}),
    ('quais são as minhas contas?', 'contas', {}, {}),
    ('quais as minhas categorias de receita?', 'categorias', {}, {}),
])
def test_perguntas_sobre_o_resto_do_app(frase, area, filtro, extra):
    assert validar(pedido(frase), CTX) == {
        'acao': 'consultar', 'area': area, 'filtro': filtro, 'pagos': False, 'por': None, **extra}


@pytest.mark.parametrize('frase', [
    'quanto gastei em impostos este mês?', 'quanto gastei com a reserva do hotel?', 'quais despesas têm investimento?'])
def test_gastos_continuam_a_ser_despesas(frase):
    assert 'area' not in pedido(frase)


@pytest.mark.parametrize('frase, trecho', [
    ('qual é a senha do Itaú?', 'Não leio nem mostro senhas'), ('qual o saldo da conta Itaú?', 'não guarda o saldo'),
    ('emprestei 100 euros ao João', 'só consulto')])
def test_o_que_nao_faz_no_resto_do_app(frase, trecho):
    op = pedido(frase)
    assert op['acao'] == 'conversa' and trecho in op['resposta']


def test_area_desconhecida_e_recusada():
    with pytest.raises(OperacaoInvalida):
        validar({'acao': 'consultar', 'area': 'senhas'}, CTX)
