import pytest

A, B = 'a@t.pt', 'b@t.pt'


def _tabelas_por_usuario(db):
    return [r['table_name'] for r in db.todos(
        "SELECT table_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND column_name = 'user_email'")]


def test_limpar_dados_so_apaga_os_proprios(db, cliente):
    for email in (A, B):
        db.exec("INSERT INTO categorias_aprendidas (padrao_descricao, categoria, user_email) "
                "VALUES ('continente', 'Mercado', %s)", (email,))
        db.despesa(email)
    assert cliente(A).post('/api/limpar_dados').status_code == 200
    assert db.todos('SELECT user_email FROM categorias_aprendidas') == [{'user_email': B}]
    assert db.todos('SELECT user_email FROM despesas_mensais') == [{'user_email': B}]


def test_trocar_email_leva_tudo(db, cliente):
    from modules.auth.db import register_user
    register_user(A, 'segredo')
    register_user(B, 'segredo')
    tabelas = _tabelas_por_usuario(db)
    # Colunas obrigatórias sem valor por omissão, por tabela.
    for t in tabelas:
        obrig = db.todos(
            "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema='public' "
            "AND table_name=%s AND is_nullable='NO' AND column_default IS NULL AND column_name<>'user_email'", (t,))
        cols = ['user_email'] + [c['column_name'] for c in obrig]
        vals = [None] + ['x' if c['data_type'] in ('text', 'character varying') else
                         ('2026-12-01' if 'date' in c['data_type'] or 'time' in c['data_type'] else
                          ('{}' if 'json' in c['data_type'] else 1)) for c in obrig]
        for email in (A, B):
            linha = [email] + vals[1:]
            if 'posicao_id' in cols:  # FK para a posição
                pos = t.replace('_mensal', '_posicoes')
                linha[cols.index('posicao_id')] = db.valor(
                    f'SELECT MIN(id) FROM {pos} WHERE user_email=%s', (email,)) or None
                if linha[cols.index('posicao_id')] is None:
                    db.exec(f'INSERT INTO {pos} (user_email) VALUES (%s)', (email,))
                    linha[cols.index('posicao_id')] = db.valor(
                        f'SELECT MIN(id) FROM {pos} WHERE user_email=%s', (email,))
            db.exec(f"INSERT INTO {t} ({','.join(cols)}) VALUES ({','.join(['%s'] * len(cols))})", linha)

    r = cliente(A).post('/api/change_email', json={'password': 'segredo', 'new_email': 'novo@t.pt'})
    assert r.status_code == 200, r.json
    for t in tabelas:
        assert db.valor(f'SELECT COUNT(*) FROM {t} WHERE user_email=%s', (A,)) == 0, t
        assert db.valor(f'SELECT COUNT(*) FROM {t} WHERE user_email=%s', ('novo@t.pt',)) >= 1, t
        assert db.valor(f'SELECT COUNT(*) FROM {t} WHERE user_email=%s', (B,)) >= 1, t


def _importacao(db, email):
    from modules.extratos.db import criar_importacao, criar_receita
    receita = criar_receita('fp1', {'estrategia': 'tabular'})
    return criar_importacao(email, 'x.csv', receita_id=receita['id'])


@pytest.mark.parametrize('acao', ['confirmar', 'descartar'])
def test_confirmar_e_descartar_de_outro_usuario_da_404(db, cliente, acao):
    imp = _importacao(db, A)
    assert cliente(B).post(f'/extratos/importacoes/{imp}/{acao}').status_code == 404
    assert db.valor('SELECT status FROM extrato_importacoes') == 'pendente'
    assert db.valor('SELECT confirmacoes FROM extrato_receitas') == 0
    assert cliente(A).post(f'/extratos/importacoes/{imp}/{acao}').status_code == 200
    esperado = {'confirmar': 'confirmada', 'descartar': 'descartada'}[acao]
    assert db.valor('SELECT status FROM extrato_importacoes') == esperado
    assert db.valor('SELECT confirmacoes FROM extrato_receitas') == (1 if acao == 'confirmar' else 0)


@pytest.mark.parametrize('vazio', ['0', '', 'nan', None])
def test_consolidacao_nao_multiplica(db, cliente, vazio):
    for email in (A, B):
        db.exec("INSERT INTO cad_despesas (user_email, despesa, tipo_despesa) VALUES (%s,'Mercado','Casa')", (email,))
    db.exec("INSERT INTO cad_despesas (user_email, despesa, tipo_despesa) VALUES (%s,'Mercado','Casa')", (A,))
    db.despesa(A, usr2=vazio)
    r = cliente(A).get('/api/despesas_mensais/consolidacao?mes=2026-12')
    assert r.status_code == 200
    assert [(x['tipo_despesa'], x['moeda'], float(x['total_geral'])) for x in r.json] == [('Casa', 'EUR', 100.0)]
    assert isinstance(r.json[0]['total_geral'], float)


def test_anual_separa_moedas(db, cliente):
    db.despesa(A, moeda='EUR')
    db.despesa(A, moeda='BRL', usr1='50', usr2='')
    assert cliente(A).post('/api/despesas_anuais/consolidar', json={'ano': 2026}).status_code == 200
    linhas = db.todos('SELECT moeda, total_geral FROM despesas_anuais ORDER BY moeda')
    assert linhas == [{'moeda': 'BRL', 'total_geral': 50.0}, {'moeda': 'EUR', 'total_geral': 100.0}]
    r = cliente(A).get('/api/relatorio_anual?ano=2026')
    assert {x['moeda'] for x in r.json} == {'EUR', 'BRL'}


def test_rota_fix_email_migration_nao_existe(db, cliente):
    db.categorias(B, 'Mercado')
    assert cliente(A).post('/api/fix_email_migration', json={'old_email': B}).status_code == 404
    assert db.valor('SELECT user_email FROM cad_despesas') == B
