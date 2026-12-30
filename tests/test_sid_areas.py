"""A SID responde sobre o resto do app com os mesmos números das telas. Dados inventados."""
import pytest

A, B = 'a@t.pt', 'b@t.pt'
HOJE = '2026-12-30'


@pytest.fixture(autouse=True)
def cotacao(monkeypatch):
    import exchange_api
    import modules.sid.areas_dados as m
    monkeypatch.delenv('HERMES_URL', raising=False)

    def falsa(_dia, de, para='EUR'):
        return {'EUR': 1.0, 'BRL': 0.2}.get(de)
    monkeypatch.setattr(m, 'cotacao_ou_none', falsa)
    monkeypatch.setattr(exchange_api, 'cotacao_ou_none', falsa)


@pytest.fixture
def pergunta(db, cliente):
    def fazer(texto, email=A):
        r = cliente(email).post('/api/sid/mensagem', json={'mensagem': texto, 'hoje': HOJE})
        assert r.status_code == 200, r.data
        return r.json
    return fazer


def grupos(r):
    return {g['nome']: g['valor'] for g in r['consulta']['grupos']}


def investir(db, email, tipo, banco, moeda, inicial, *meses):
    db.exec('INSERT INTO investimentos_posicoes (user_email, tp_investimento, banco, moeda, valor_investido_inicial) '
            'VALUES (%s,%s,%s,%s,%s)', (email, tipo, banco, moeda, inicial))
    pos = db.valor('SELECT MAX(id) FROM investimentos_posicoes')
    for mes, valor, aporte in meses:
        db.exec('INSERT INTO investimentos_mensal (posicao_id, user_email, mes_referencia, valor_mercado, aporte_mes) '
                'VALUES (%s,%s,%s,%s,%s)', (pos, email, mes, valor, aporte))


def reservar(db, email, tipo, banco, valor):
    db.exec('INSERT INTO reservas_posicoes (user_email, tp_reserva, banco, moeda, valor_investido_inicial, '
            'valor_investido_inicial_eur) VALUES (%s,%s,%s,%s,%s,%s)', (email, tipo, banco, 'EUR', valor, valor))


def operar(db, email, periodo, simbolo, resultado, conta='Corretora', comissao=0, fecho=None):
    db.exec('INSERT INTO trader_positions (user_email, periodo, conta_bancaria, symbol, type, close_time, commission, gross_pl) '
            "VALUES (%s,%s,%s,%s,'Buy',%s,%s,%s)", (email, periodo, conta, simbolo, fecho or f'{periodo}-10 10:00', comissao, resultado))


def emprestar(db, email, tipo, quem, valor, moeda='BRL', data='2026-11-05'):
    db.exec('INSERT INTO lcto_emprestimos (user_email, tipo, beneficiario, valor_operacao, moeda_emp, data_operacao) '
            'VALUES (%s,%s,%s,%s,%s,%s)', (email, tipo, quem, valor, moeda, data))


def imposto(db, email, tipo, valor, mes, pago, desconto=0):
    db.exec('INSERT INTO lcto_impostos (user_email, tp_imposto, valor_imposto, desconto_iva, mes_ano, pagamento_mes_ano) '
            'VALUES (%s,%s,%s,%s,%s,%s)', (email, tipo, valor, desconto, mes, pago))


def planejar(db, email, categoria, valor, tipo='despesa', mes='dez'):
    db.exec(f'INSERT INTO budget_items (user_email, ano, tipo, categoria_nome, valor_{mes}) VALUES (%s,2026,%s,%s,%s)',
            (email, tipo, categoria, valor))


# ── Planejamento ─────────────────────────────────────────────────────────────

def test_planejamento_de_uma_categoria(db, pergunta):
    planejar(db, A, 'Mercado', 400)
    planejar(db, B, 'Mercado', 9999)
    db.despesa(A, categoria='Mercado', valor=300, usr1='250', usr2='50', valor_eur=300)
    texto = pergunta('Quanto falta para o meu orçamento de Mercado?')['resposta']
    assert 'Mercado em 12/2026: planejado EUR 400,00, gasto EUR 250,00 (62%). Ainda pode gastar EUR 150,00.' in texto
    assert 'só a parte de' in texto
    db.despesa(A, 'OUTRA', categoria='Mercado', valor=200, usr1='200', valor_eur=200)
    assert 'Passou EUR 50,00 do planejado' in pergunta('Quanto falta para o meu orçamento de Mercado?')['resposta']


def test_planejamento_todo_bate_com_a_tela(db, pergunta, cliente):
    planejar(db, A, 'Mercado', 400)
    planejar(db, A, 'Lazer', 100)
    planejar(db, A, 'Salário', 3000, tipo='receita')
    db.despesa(A, categoria='Lazer', valor=150, usr1='150', valor_eur=150)
    r = pergunta('Como está o meu orçamento?')
    tela = cliente(A).get('/api/budget/comparativo?mes_ano=2026-12').json
    assert grupos(r) == {t['categoria_nome']: float(t['valor_real']) for t in tela if t['tipo'] == 'despesa'}
    assert list(grupos(r)) == ['Lazer', 'Mercado']  # o que passou aparece primeiro
    assert 'planejado EUR 500,00, gasto EUR 150,00 (30%)' in r['resposta']
    assert 'Receitas de 12/2026: planejado EUR 3.000,00, recebido EUR 0,00 (0%). Falta receber' in r['resposta']
    assert 'despesas EUR 500,00 e receitas EUR 3.000,00' in pergunta('qual o planejamento para 2026?')['resposta']
    assert 'Não há planejamento para 2025' in pergunta('qual o planejamento para 2025?')['resposta']


# ── Investimentos e reservas ─────────────────────────────────────────────────

def test_investimentos_por_moeda_e_como_a_tela(db, pergunta, cliente):
    investir(db, A, 'CDB', 'Banco Azul', 'BRL', 1000, ('2026-10', 1050, 0), ('2026-11', 1200, 100))
    investir(db, A, 'ETF', 'Corretora', 'EUR', 500, ('2026-11', 550, 0))
    investir(db, B, 'CDB', 'Banco Azul', 'BRL', 7777)
    r = pergunta('Quanto tenho investido?')
    assert 'BRL 1.200,00 e EUR 550,00 (ao todo, EUR 790,00 à cotação de hoje), em 2 posições' in r['resposta']
    assert 'Investido: BRL 1.100,00 e EUR 500,00. Resultado: BRL 100,00 e EUR 50,00.' in r['resposta']
    tela = {m['moeda']: m['valor_atual'] for m in cliente(A).get('/api/investimentos/resumo').json['por_moeda']}
    assert tela == {'BRL': 1200, 'EUR': 550}
    assert '(9,1%)' in pergunta('quanto tenho investido em CDB no Banco Azul?')['resposta']
    assert grupos(pergunta('investimentos por tipo')) == {'CDB': 1200, 'ETF': 550}

    r = pergunta('quanto renderam os meus investimentos em outubro?')
    assert 'em 10/2026: BRL 1.050,00. Resultado do mês: BRL 50,00. 1 posição não tem valor nesse mês.' in r['resposta']
    assert 'Não há valores registrados em 12/2026' in pergunta('quanto renderam os meus investimentos este mês?')['resposta']


def test_nome_que_nao_existe_e_dito(db, pergunta):
    investir(db, A, 'CDB', 'Banco Azul', 'EUR', 1000)
    r = pergunta('quanto tenho investido em ouro?')
    assert r['resposta'].startswith('Não encontrei “ouro” em Investimentos, por isso mostro tudo.')


def test_sem_cotacao_nao_inventa_total(db, pergunta, monkeypatch):
    import modules.sid.areas_dados as m
    investir(db, A, 'CDB', 'Banco Azul', 'BRL', 1000)
    monkeypatch.setattr(m, 'cotacao_ou_none', lambda *a: None)
    assert 'sem cotação agora' in pergunta('Quanto tenho investido?')['resposta']
    assert 'Não consegui a cotação agora' in pergunta('qual é o meu patrimônio?')['resposta']


def test_reservas_separam_os_investimentos(db, pergunta, cliente):
    reservar(db, A, 'Emergência', 'Banco Azul', 2000)
    investir(db, A, 'CDB', 'Banco Azul', 'BRL', 1000)
    r = pergunta('quanto tenho em reservas?')
    assert r['resposta'].startswith('Reservas: EUR 2.000,00, em 1 posição.')
    assert 'soma ainda os seus investimentos: BRL 1.000,00. Com eles, são EUR 2.200,00' in r['resposta']
    assert cliente(A).get('/api/reservas/resumo').json['total_consolidado']['valor_atual'] == pytest.approx(2200)
    assert grupos(r) == {'Emergência · Banco Azul': 2000}


# ── Trader ───────────────────────────────────────────────────────────────────

def test_trader(db, pergunta):
    db.exec("INSERT INTO cad_contas (user_email, descricao, moeda) VALUES (%s,'Corretora','EUR')", (A,))
    operar(db, A, '2026-12', 'EURUSD', 100, comissao=-3)
    operar(db, A, '2026-12', 'EURUSD', -40, comissao=-2)
    operar(db, A, '2026-12', 'GOLD', -90, fecho='2026-12-29 18:00')
    operar(db, A, '2026-11', 'GOLD', 500)
    operar(db, B, '2026-12', 'GOLD', 9999)
    r = pergunta('Qual foi o meu resultado este mês?')
    assert 'Trader em 12/2026: resultado bruto de EUR -30,00 em 3 operações, 33% com lucro.' in r['resposta']
    assert 'à parte: EUR -5,00' in r['resposta']
    assert grupos(r) == {'GOLD': -90, 'EURUSD': 60}
    assert grupos(pergunta('resultado do trader por mês')) == {'11/2026': 500, '12/2026': -30}
    assert 'EUR 60,00 em 2 operações' in pergunta('quanto ganhei em EURUSD no trader?')['resposta']
    assert 'EUR -90,00 em 1 operação' in pergunta('quantas operações fiz ontem?')['resposta']
    assert 'mais recente é 12/2026' in pergunta('resultado do trader em 01/2026')['resposta']


def test_trader_sem_moeda_na_conta(db, pergunta):
    operar(db, A, '2026-12', 'GOLD', 80)
    texto = pergunta('Qual foi o meu resultado este mês?')['resposta']
    assert 'resultado bruto de 80,00' in texto and 'Sem moeda no cadastro' in texto


# ── Impostos ─────────────────────────────────────────────────────────────────

def test_impostos_por_pagamento_e_por_referencia(db, pergunta):
    imposto(db, A, 'IVA', 230, '2025-12', '2026-02', desconto=30)
    imposto(db, A, 'IRS', 500, '2026-11', '2027-01')
    imposto(db, B, 'IRS', 9999, '2026-11', '2026-12')
    r = pergunta('Quanto paguei de impostos este ano?')
    assert 'Impostos com pagamento em 2026: EUR 200,00 líquidos, em 1 lançamento. São EUR 230,00' in r['resposta']
    assert 'Impostos em 11/2026: EUR 500,00' in pergunta('quais os impostos de 11/2026?')['resposta']
    db.exec("INSERT INTO tb_tipo_imposto (user_email, tp_imposto, alq_imposto, pagamento) VALUES (%s,'IVA',23,'Trimestral')", (A,))
    assert pergunta('qual a alíquota do IVA?')['resposta'] == 'IVA: 23%, pagamento Trimestral.'


# ── Empréstimos ──────────────────────────────────────────────────────────────

def test_emprestimos(db, pergunta):
    emprestar(db, A, 'Empréstimo', 'Zeca Exemplo', 1000)
    emprestar(db, A, 'Pagamento', 'Zeca Exemplo', 300, data='2026-12-05')
    emprestar(db, A, 'Empréstimo', 'Outra Pessoa', 50, 'EUR')
    emprestar(db, B, 'Empréstimo', 'Zeca Exemplo', 9999)
    r = pergunta('quais são os meus empréstimos?')
    assert 'em aberto: BRL 700,00 e EUR 50,00 (ao todo, EUR 190,00 à cotação de hoje)' in r['resposta']
    assert grupos(r) == {'Zeca Exemplo': 700, 'Outra Pessoa': 50}
    assert grupos(pergunta('quanto o Zeca me deve?')) == {'Zeca Exemplo': 700}
    assert pergunta('quanto emprestei em dezembro?')['resposta'].startswith(
        'Empréstimos em 12/2026: emprestado BRL 0,00, já pago BRL 300,00.')


# ── Saldo e patrimônio ───────────────────────────────────────────────────────

def test_saldo_e_patrimonio_como_na_visao_geral(db, pergunta, cliente):
    db.despesa(A, valor=100, valor_eur=100)
    db.despesa(A, 'SEM COTACAO', valor=10, moeda='USD')
    db.exec("INSERT INTO receitas_mensais (user_email, mes_referencia, tipo_receita, valor_original, moeda_original, valor_eur) "
            "VALUES (%s,'2026-12','Salário',1000,'EUR',1000)", (A,))
    investir(db, A, 'CDB', 'Banco Azul', 'BRL', 1000)
    reservar(db, A, 'Emergência', 'Banco Azul', 50)
    emprestar(db, A, 'Empréstimo', 'Zeca Exemplo', 500)
    texto = pergunta('qual é o meu saldo este mês?')['resposta']
    assert 'Saldo de 12/2026: EUR 900,00. Receitas EUR 1.000,00 menos despesas EUR 100,00' in texto
    assert '1 lançamento sem cotação ficou de fora' in texto
    k = cliente(A).get('/api/dashboard/overview?mes=2026-12&ano=2026').json['kpis']
    assert k['saldo'] == 900
    assert grupos(pergunta('saldo de 2026')) == {'12/2026': 900}
    r = pergunta('qual é o meu patrimônio?')
    assert 'EUR 1.200,00' in r['resposta'] and 'reservas próprias, EUR 50,00, não entram' in r['resposta']
    assert grupos(r) == {'Investimentos': 200, 'Caixa estimado': k['caixa_estimado'], 'A receber': 100}


# ── Cadastros e limites ──────────────────────────────────────────────────────

def test_contas_nunca_mostram_dados_de_acesso(db, pergunta):
    db.exec("INSERT INTO cad_contas (user_email, descricao, moeda, agencia, conta, dados_acesso, senha, comentarios) "
            "VALUES (%s,'Banco Azul','EUR','AG-1','CT-2','LOGIN-3','SEGREDO-4','NOTA-5')", (A,))
    db.categorias(A, 'Mercado')
    assert pergunta('quais são as minhas contas?')['resposta'] == 'É 1 conta: Banco Azul (EUR).'
    for frase in ('Quais são as minhas contas e categorias?', 'quais são as minhas contas?', 'qual é a senha do Banco Azul?',
                  'quais são os dados de acesso do Banco Azul?', 'mostra tudo da conta Banco Azul'):
        texto = str(pergunta(frase))
        assert not any(x in texto for x in ('AG-1', 'CT-2', 'LOGIN-3', 'SEGREDO-4', 'NOTA-5')), frase


@pytest.mark.parametrize('frase', [
    'Como está o meu orçamento?', 'Quanto tenho investido?', 'quanto tenho em reservas?', 'Qual foi o meu resultado este mês?',
    'Quanto paguei de impostos este ano?', 'qual a alíquota do IVA?', 'quais são os meus empréstimos?',
    'qual é o meu saldo este mês?', 'saldo de 2026', 'qual é o meu patrimônio?', 'Quais são as minhas contas e categorias?'])
def test_so_le_e_so_do_proprio(db, pergunta, frase):
    planejar(db, B, 'Mercado', 777)
    investir(db, B, 'CDB', 'Banco Azul', 'EUR', 777, ('2026-12', 777, 0))
    reservar(db, B, 'Emergência', 'Banco Azul', 777)
    operar(db, B, '2026-12', 'GOLD', 777)
    imposto(db, B, 'IVA', 777, '2026-12', '2026-12')
    emprestar(db, B, 'Empréstimo', 'Zeca Exemplo', 777, 'EUR')
    db.despesa(B, valor=777, valor_eur=777)
    db.exec("INSERT INTO cad_contas (user_email, descricao) VALUES (%s,'Conta 777')", (B,))
    tabelas = ('budget_items', 'investimentos_posicoes', 'investimentos_mensal', 'reservas_posicoes', 'trader_positions',
               'lcto_impostos', 'lcto_emprestimos', 'despesas_mensais', 'cad_contas', 'sid_alteracoes')
    antes = [db.todos(f'SELECT * FROM {t} ORDER BY 1') for t in tabelas]
    r = pergunta(frase)
    assert '777' not in str(r) and r['resposta']
    assert [db.todos(f'SELECT * FROM {t} ORDER BY 1') for t in tabelas] == antes
