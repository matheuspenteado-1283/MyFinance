import json

import pytest

A, B = 'a@t.pt', 'b@t.pt'


@pytest.fixture(autouse=True)
def cotacao(monkeypatch):
    import modules.sid.operacoes as m
    monkeypatch.setattr(m, 'cotacao_ou_none', lambda d, de, para='EUR': {'EUR': 1.0, 'BRL': 0.16}.get(de))
    monkeypatch.delenv('HERMES_URL', raising=False)
    monkeypatch.delenv('HERMES_API_KEY', raising=False)


@pytest.fixture
def dados(db):
    db.categorias(A, 'Mercado', 'Transporte', 'Lazer')
    db.categorias(B, 'Mercado', 'Transporte')
    db.despesa(A, 'UBER TRIP 1', 'Lazer', valor=10, usr1='7', usr2='3', mes='2026-10', valor_eur=10)
    db.despesa(A, 'UBER TRIP 2', 'Lazer', valor=20, mes='2026-11', valor_eur=20)
    db.despesa(A, 'CONTINENTE', 'Mercado', valor=30, valor_eur=30)
    db.despesa(B, 'UBER TRIP 3', 'Mercado', valor=40, valor_eur=40)
    return db


def lanc(descricao, **k):
    return {'id': descricao, 'data': '2026-12-01', 'descricao': descricao, 'valor_original': 10.0, 'moeda': 'BRL',
            'cambio': 0.16, 'valor_eur': 1.6, 'pag1': 10.0, 'pag2': 0, 'categoria': 'Não Categorizado',
            'origem': 'nenhuma', 'sugestao': None, 'periodo': '2026-12', 'is_debit': True, 'conta_bancaria': 'Itaú', **k}


def pedir(c, mensagem, lancamentos=()):
    r = c.post('/api/sid/mensagem', json={'mensagem': mensagem, 'lancamentos': list(lancamentos)})
    assert r.status_code == 200, r.data
    return r.json


def autorizar(c, r, linhas):
    """O "sim" do usuário à proposta da SID para o extrato aberto."""
    return c.post('/api/sid/mensagem', json={'operacao': r['confirmar']['operacao'], 'confirmado': True,
                                             'lancamentos': list(linhas)}).json


def corrigir(c, mensagem, lancamentos):
    r = pedir(c, mensagem, lancamentos)
    assert 'lancamentos' not in r and r['resposta'].endswith('?')
    return autorizar(c, r, lancamentos)


def confirmado(corpo):
    return {**corpo, 'confirmado': True}


def categorias(db, email=A):
    return {r['descricao']: r['categoria_final'] for r in
            db.todos('SELECT descricao, categoria_final FROM despesas_mensais WHERE user_email=%s', (email,))}


@pytest.mark.parametrize('rota', ['mensagem', 'aplicar', 'gravar', 'lancar', 'desfazer/1'])
def test_exige_login(app, db, rota):
    assert app.test_client().post(f'/api/sid/{rota}', json={}).status_code == 401


def test_corrige_o_extrato_em_curso_sem_gravar(dados, cliente):
    r = corrigir(cliente(A), 'tudo que for Uber é Transporte', [lanc('UBER X'), lanc('LIDL')])
    assert [t['categoria'] for t in r['lancamentos']] == ['Transporte', 'Não Categorizado']
    assert r['alterados'] == 1 and '1 lançamento' in r['resposta']
    assert categorias(dados)['UBER TRIP 1'] == 'Lazer'


def test_gravar_aprende_e_nao_duplica(dados, cliente):
    c = cliente(A)
    linhas = corrigir(c, 'Uber é Transporte', [lanc('UBER X'), lanc('LIDL')])['lancamentos']
    r = c.post('/api/sid/gravar', json=confirmado({'lancamentos': linhas})).json
    assert r['gravados'] == 2
    assert categorias(dados)['UBER X'] == 'Transporte'
    regras = {x['padrao_descricao'] for x in dados.todos('SELECT * FROM categorias_aprendidas WHERE user_email=%s', (A,))}
    assert regras == {'uber', 'uber x'}
    from modules.extratos.categorizer import Categorizador
    assert Categorizador.do_usuario(A).classificar('UBER EATS 99')['categoria'] == 'Transporte'
    assert c.post('/api/sid/gravar', json=confirmado({'lancamentos': linhas})).json['gravados'] == 0


def test_gravar_sem_moeda_recusa_tudo(dados, cliente):
    r = cliente(A).post('/api/sid/gravar', json=confirmado({'lancamentos': [lanc('X'), lanc('Y', moeda=None)]}))
    assert r.status_code == 400
    assert 'X' not in categorias(dados)


def test_gravar_nao_aceita_categoria_de_fora(dados, cliente):
    cliente(A).post('/api/sid/gravar', json=confirmado({'lancamentos': [lanc('X', categoria='Inventada', mudou=True)]}))
    assert categorias(dados)['X'] == 'Não Categorizado'
    assert dados.valor('SELECT COUNT(*) FROM categorias_aprendidas') == 0


def test_gravados_pedem_confirmacao_e_desfazem(dados, cliente):
    c = cliente(A)
    antes = dados.todos('SELECT * FROM despesas_mensais ORDER BY id')
    r = pedir(c, 'tudo que for Uber é Transporte')
    assert len(r['confirmar']['ids']) == 2 and len(r['exemplos']) == 2
    assert dados.todos('SELECT * FROM despesas_mensais ORDER BY id') == antes
    r = c.post('/api/sid/aplicar', json=confirmado(r['confirmar'])).json
    assert categorias(dados) == {'UBER TRIP 1': 'Transporte', 'UBER TRIP 2': 'Transporte', 'CONTINENTE': 'Mercado'}
    assert categorias(dados, B) == {'UBER TRIP 3': 'Mercado'}
    # Só a categoria mudou: divisão, status e o resto ficam iguais.
    for a, d in zip(antes, dados.todos('SELECT * FROM despesas_mensais ORDER BY id')):
        assert {**a, 'categoria_final': 0} == {**d, 'categoria_final': 0}
    assert dados.valor('SELECT COUNT(*) FROM categorias_aprendidas') == 3

    assert cliente(B).post(f'/api/sid/desfazer/{r["alteracao_id"]}', json=confirmado({})).status_code == 404
    assert cliente(A).post(f'/api/sid/desfazer/{r["alteracao_id"]}', json=confirmado({})).status_code == 200
    assert dados.todos('SELECT * FROM despesas_mensais ORDER BY id') == antes
    assert dados.valor('SELECT COUNT(*) FROM categorias_aprendidas') == 0
    assert cliente(A).post(f'/api/sid/desfazer/{r["alteracao_id"]}', json=confirmado({})).status_code == 404


def test_desfazer_respeita_mudancas_posteriores(dados, cliente):
    c = cliente(A)
    r = c.post('/api/sid/aplicar', json=confirmado(pedir(c, 'Uber é Transporte')['confirmar'])).json
    dados.exec("UPDATE despesas_mensais SET categoria_final='Mercado' WHERE descricao='UBER TRIP 1'")
    texto = c.post(f'/api/sid/desfazer/{r["alteracao_id"]}', json=confirmado({})).json['resposta']
    assert categorias(dados)['UBER TRIP 1'] == 'Mercado' and categorias(dados)['UBER TRIP 2'] == 'Lazer'
    assert 'Não mexi em 1' in texto


def test_aplicar_nao_toca_em_ids_de_outro(dados, cliente):
    ids = [r['id'] for r in dados.todos('SELECT id FROM despesas_mensais')]
    cliente(A).post('/api/sid/aplicar', json={'confirmado': True, 'ids': ids, 'operacao': {
        'acao': 'alterar', 'filtro': {'todos': True}, 'mudar': {'moeda': 'BRL'}}})
    assert dados.valor('SELECT moeda FROM despesas_mensais WHERE user_email=%s', (B,)) == 'EUR'
    r = dados.todos("SELECT moeda, valor_original::text v, valor_eur::text e FROM despesas_mensais WHERE descricao='CONTINENTE'")
    assert r == [{'moeda': 'BRL', 'v': '30', 'e': '4.8'}]


def test_valor_nan_antigo_nao_impede_a_correcao(dados, cliente):
    dados.exec("UPDATE despesas_mensais SET valor_eur='NaN' WHERE descricao='UBER TRIP 1'")
    c = cliente(A)
    r = c.post('/api/sid/aplicar', json=confirmado(pedir(c, 'Uber é Transporte')['confirmar']))
    assert r.status_code == 200
    assert c.post(f'/api/sid/desfazer/{r.json["alteracao_id"]}', json=confirmado({})).status_code == 200
    assert categorias(dados)['UBER TRIP 1'] == 'Lazer'


def test_nao_apaga_gravados(dados, cliente):
    assert 'Não apago' in pedir(cliente(A), 'apaga tudo com Uber')['resposta']
    assert dados.valor('SELECT COUNT(*) FROM despesas_mensais') == 4


def test_pedido_que_nao_entende_mostra_exemplos(dados, cliente):
    assert 'por exemplo' in pedir(cliente(A), 'faz a tua magia')['resposta']


def test_comentario_no_extrato_e_nos_gravados(dados, cliente):
    c = cliente(A)
    linhas = corrigir(c, 'muda os Comentários para SID-301226', [lanc('UBER X'), lanc('LIDL')])['lancamentos']
    assert [t['comentarios'] for t in linhas] == ['SID-301226'] * 2
    c.post('/api/sid/gravar', json=confirmado({'lancamentos': linhas}))

    def comentarios():
        return {r['descricao']: r['comentarios'] for r in dados.todos('SELECT descricao, comentarios FROM despesas_mensais')}
    dados.exec("UPDATE despesas_mensais SET comentarios='antigo' WHERE descricao='UBER TRIP 1'")
    antes = comentarios()
    assert antes['LIDL'] == 'SID-301226'
    r = pedir(c, 'coloca SID-999 nos comentários da Uber')
    assert len(r['confirmar']['ids']) == 3 and 'comentário “SID-999”' in r['resposta']
    r = c.post('/api/sid/aplicar', json=confirmado(r['confirmar'])).json
    depois = comentarios()
    assert depois == {**antes, 'UBER TRIP 1': 'SID-999', 'UBER TRIP 2': 'SID-999', 'UBER X': 'SID-999'}
    assert dados.valor('SELECT COUNT(*) FROM categorias_aprendidas') == 0
    c.post(f'/api/sid/desfazer/{r["alteracao_id"]}', json=confirmado({}))
    assert comentarios() == antes


def test_outras_mudancas_mantem_o_comentario(dados, cliente):
    dados.exec("UPDATE despesas_mensais SET comentarios='antigo' WHERE descricao='UBER TRIP 1'")
    c = cliente(A)
    c.post('/api/sid/aplicar', json=confirmado(pedir(c, 'Uber é Transporte')['confirmar']))
    assert dados.valor("SELECT comentarios FROM despesas_mensais WHERE descricao='UBER TRIP 1'") == 'antigo'


# ── Hermes ───────────────────────────────────────────────────────────────────

@pytest.fixture
def agente(monkeypatch):
    import modules.sid.hermes as h
    monkeypatch.setenv('HERMES_URL', 'https://agente.exemplo/')
    monkeypatch.setenv('HERMES_API_KEY', 'chave-de-teste')
    estado = {'pedidos': [], 'resposta': '{}'}

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {'choices': [{'message': {'content': estado['resposta']}}]}

    def post(url, **k):
        if estado['resposta'] is None:
            raise h.requests.ConnectionError('fora do ar')
        estado['pedidos'].append((url, k))
        return R()

    monkeypatch.setattr(h.requests, 'post', post)
    return estado


def test_hermes_traduz_o_que_o_app_nao_entende(dados, cliente, agente):
    agente['resposta'] = '```json\n' + json.dumps(
        {'acao': 'alterar', 'filtro': {'texto': 'Uber'}, 'mudar': {'categoria': 'transporte'}}) + '\n```'
    r = corrigir(cliente(A), 'arruma aquelas corridas de carro da Uber', [lanc('UBER X')])
    assert r['lancamentos'][0]['categoria'] == 'Transporte'
    url, k = agente['pedidos'][0]
    assert url == 'https://agente.exemplo/v1/chat/completions' and k['timeout'] <= 60


def test_pedidos_simples_nao_saem_do_app(dados, cliente, agente):
    pedir(cliente(A), 'Uber é Transporte', [lanc('UBER X')])
    assert agente['pedidos'] == []


def test_o_que_nunca_sai(dados, cliente, agente):
    dados.exec("INSERT INTO cad_usuarios (user_email, nome) VALUES (%s, 'Beatriz Moura')", (A,))
    dados.categorias(A, 'Cursos Beatriz')
    agente['resposta'] = '{"acao":"alterar","filtro":{"texto":"udemy"},"mudar":{"categoria":"Categoria 1"}}'
    r = corrigir(cliente(A), 'arruma: udemy vai em cursos beatriz, IBAN PT50 0002 0123 1234 5678 9015 4, '
                          'nif 123456789, fala com ana@x.pt ou com a Beatriz ok',
              [lanc('UDEMY', valor_original=777.77, comentarios='SEGREDO')])
    assert r['lancamentos'][0]['categoria'] == 'Cursos Beatriz'
    enviado = json.dumps(agente['pedidos'][0][1]['json'], ensure_ascii=False).lower()
    for proibido in ('beatriz', 'moura', '0123', '123456789', 'ana@x.pt', '777', 'segredo', A, 'itaú'):
        assert proibido not in enviado, proibido


@pytest.mark.parametrize('resposta', [
    None, 'não sei', '[]', '{"acao":"apagar_tudo"}',
    '{"acao":"alterar","filtro":{"todos":true},"mudar":{"categoria":"Inventada"}}'])
def test_resposta_ma_do_hermes_nao_altera_nada(dados, cliente, agente, resposta):
    agente['resposta'] = resposta
    r = pedir(cliente(A), 'faz a tua magia', [lanc('UBER X')])
    assert 'lancamentos' not in r and r['resposta']


@pytest.mark.parametrize('falha,texto', [
    ('tempo', 'demorou demais'), (401, 'código 401'), (503, 'código 503'), ('ligacao', 'não consegui ligar'),
    ('prosa', 'não percebi a resposta')])
def test_diz_porque_o_hermes_falhou(dados, cliente, agente, monkeypatch, caplog, falha, texto):
    import modules.sid.hermes as h

    def post(url, **k):
        if falha == 'tempo':
            raise h.requests.ReadTimeout()
        if falha == 'ligacao':
            raise h.requests.ConnectionError('https://agente.exemplo/segredo')
        r = h.requests.Response()
        r.status_code = falha if isinstance(falha, int) else 200
        r._content = json.dumps({'choices': [{'message': {'content': 'Claro! Já tratei disso.'}}]}).encode()
        return r
    monkeypatch.setattr(h.requests, 'post', post)
    r = pedir(cliente(A), 'faz a tua magia', [lanc('UBER X')])
    assert texto in r['resposta'].lower() and 'lancamentos' not in r
    assert 'segredo' not in caplog.text and 'chave-de-teste' not in caplog.text


def test_hermes_com_texto_e_chaves_a_volta(dados, cliente, agente):
    agente['resposta'] = ('Vou usar {filtro} assim:\n{"acao":"alterar","filtro":{"todos":true},'
                          '"mudar":{"comentario":"SID-301226"}}\nFeito.')
    r = corrigir(cliente(A), 'quero a etiqueta SID-301226 em cada linha', [lanc('UBER X')])
    assert r['lancamentos'][0]['comentarios'] == 'SID-301226'


def test_comentario_com_nome_nao_volta_truncado(dados, cliente, agente):
    dados.exec("INSERT INTO cad_usuarios (nome, user_email) VALUES ('Ana Prado', %s)", (A,))
    agente['resposta'] = '{"acao":"alterar","filtro":{"todos":true},"mudar":{"comentario":"Jantar da"}}'
    c = cliente(A)
    r = pedir(c, 'quero a etiqueta Jantar da Ana em cada linha', [lanc('UBER X')])
    assert 'aspas' in r['resposta'] and 'lancamentos' not in r
    r = corrigir(c, 'coloca "Jantar da Ana" nos comentários', [lanc('UBER X')])
    assert r['lancamentos'][0]['comentarios'] == 'Jantar da Ana' and len(agente['pedidos']) == 1


def test_do_extrato_sao_todos_os_que_estao_a_vista(dados, cliente):
    r = corrigir(cliente(A), 'muda os comentários do extrato para SID-301226', [lanc('UBER X'), lanc('LIDL')])
    assert r['alterados'] == 2


def test_desfazer_alteracao_anterior_aos_comentarios(dados, cliente):
    c = cliente(A)
    dados.exec("UPDATE despesas_mensais SET comentarios='meu' WHERE descricao='UBER TRIP 1'")
    r = c.post('/api/sid/aplicar', json=confirmado(pedir(c, 'Uber é Transporte')['confirmar'])).json
    dados.exec("""UPDATE sid_alteracoes SET
        antes=(SELECT jsonb_agg(x - 'comentarios') FROM jsonb_array_elements(antes) x),
        depois=(SELECT jsonb_agg(x - 'comentarios') FROM jsonb_array_elements(depois) x)""")
    assert 'Desfeito: repus 2' in c.post(f'/api/sid/desfazer/{r["alteracao_id"]}', json=confirmado({})).json['resposta']
    assert dados.valor("SELECT comentarios FROM despesas_mensais WHERE descricao='UBER TRIP 1'") == 'meu'


# ── Perguntas ───────────────────────────────────────────────────────────────

def perguntar(c, texto, **k):
    r = c.post('/api/sid/mensagem', json={'mensagem': texto, 'hoje': '2026-12-30', 'fuso': 0, **k}).json
    assert 'confirmar' not in r and 'lancamentos' not in r
    return r


def test_so_responde_com_os_dados_do_proprio_usuario(dados, cliente):
    r = perguntar(cliente(A), 'quais lançamentos existem?')
    assert {t['descricao'] for t in r['consulta']['linhas']} == {'UBER TRIP 1', 'UBER TRIP 2', 'CONTINENTE'}
    assert {t['descricao'] for t in perguntar(cliente(B), 'quais lançamentos existem?')['consulta']['linhas']} == {'UBER TRIP 3'}


def test_total_por_moeda_e_em_eur(dados, cliente):
    dados.exec("UPDATE despesas_mensais SET moeda='EUR' WHERE user_email=%s", (A,))
    dados.exec("UPDATE despesas_mensais SET moeda='BRL', valor_original=1234.5, valor_eur=200 WHERE descricao='CONTINENTE'")
    r = perguntar(cliente(A), 'quanto gastei?')
    assert 'EUR 30,00' in r['resposta'] and 'BRL 1.234,50' in r['resposta'] and '230,00' in r['resposta']
    dados.exec("UPDATE despesas_mensais SET valor_eur=NULL WHERE descricao='CONTINENTE'")
    r = perguntar(cliente(A), 'quanto gastei?')
    assert '1 sem cotação' in r['resposta'] and '230,00' not in r['resposta']


def test_por_categoria_ordena_do_maior(dados, cliente):
    dados.exec("UPDATE despesas_mensais SET moeda='EUR' WHERE user_email=%s", (A,))
    g = perguntar(cliente(A), 'quanto gastei por categoria?')['consulta']['grupos']
    assert sorted((x['nome'], x['valor'], x['quantidade']) for x in g) == [('Lazer', 30, 2), ('Mercado', 30, 1)]


def test_hoje_sem_despesas_diz_o_que_foi_gravado_hoje(dados, cliente):
    dados.exec("UPDATE despesas_mensais SET data='2026-12-01', criado_em='2026-12-29 10:00:00+00'")
    dados.exec("UPDATE despesas_mensais SET criado_em='2026-12-30 23:30:00.5+00' WHERE descricao='CONTINENTE'")
    r = perguntar(cliente(A), 'Quais lançamentos foram feitos hoje?')
    assert [t['descricao'] for t in r['consulta']['linhas']] == ['CONTINENTE']
    assert 'Não há lançamentos com data de 30/12/2026' in r['resposta'] and '1 lançamento com gravação em 30/12/2026' in r['resposta']
    # 23:30 em UTC já é dia 31 uma hora a leste.
    assert 'consulta' not in perguntar(cliente(A), 'Quais lançamentos foram feitos hoje?', fuso=60)


def test_receitas_lancadas_a_mao_contam_uma_vez(dados, cliente):
    dados.exec("UPDATE despesas_mensais SET receita=1, moeda='EUR' WHERE descricao='CONTINENTE'")
    for despesa_id, valor in ((dados.valor("SELECT id FROM despesas_mensais WHERE descricao='CONTINENTE'"), 30), (None, 70)):
        dados.exec("INSERT INTO receitas_mensais (user_email, data, tipo_receita, valor_original, moeda_original, valor_eur, "
                   "mes_referencia, despesa_mensal_id) VALUES (%s,'2026-12-02','Salário',%s,'EUR',%s,'2026-12',%s)",
                   (A, valor, valor, despesa_id))
    assert 'EUR 100,00' in perguntar(cliente(A), 'quanto recebi?')['resposta']
    # Uma correção não pode chegar às receitas lançadas à mão.
    r = pedir(cliente(A), 'coloca X1 nos comentários')
    assert len(r['confirmar']['ids']) == 3


def test_pergunta_sobre_o_extrato_aberto(dados, cliente):
    r = perguntar(cliente(A), 'quantos lançamentos do extrato estão sem categoria?', lancamentos=[lanc('X'), lanc('Y', categoria='Lazer')])
    assert 'extrato' in r['resposta'] and '1 lançamento' in r['resposta']
    assert 'gravados' in perguntar(cliente(A), 'quantos lançamentos existem?', lancamentos=[lanc('X')])['resposta']


def test_hermes_traduz_perguntas_sem_ver_os_dados(dados, cliente, agente):
    agente['resposta'] = '{"acao":"consultar","filtro":{"texto":"uber"},"medida":"quantidade"}'
    r = perguntar(cliente(A), 'me conta aí se andei muito de carro com a tal da Uber ultimamente')
    assert '2 lançamentos' in r['resposta']
    enviado = json.dumps(agente['pedidos'][0][1]['json'], ensure_ascii=False)
    assert 'UBER TRIP' not in enviado and 'CONTINENTE' not in enviado and '2026-12-30' in enviado


def test_hermes_em_prosa_tem_segunda_oportunidade(dados, cliente, agente, monkeypatch):
    import modules.sid.hermes as h
    respostas = ['Claro! Vou ver os seus dados.', '{"acao":"consultar","filtro":{"todos":true},"medida":"quantidade"}']
    enviados = []

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {'choices': [{'message': {'content': respostas[len(enviados) - 1]}}]}

    def post(url, **k):
        enviados.append(k)
        return R()
    monkeypatch.setattr(h.requests, 'post', post)
    assert '3 lançamentos' in perguntar(cliente(A), 'faz a tua magia aí com tudo o que tens')['resposta']
    assert len(enviados) == 2 and enviados[1]['timeout'] <= enviados[0]['timeout']


# ── Lançamentos novos ───────────────────────────────────────────────────────

def test_lancar_so_grava_depois_de_confirmar(dados, cliente):
    c = cliente(A)
    r = c.post('/api/sid/mensagem', json={'mensagem': 'gastei 25 reais no Uber hoje', 'hoje': '2026-12-30'}).json
    assert 'BRL 25,00' in r['resposta'] and '30/12/2026' in r['resposta'] and r['novo']['categoria']
    assert dados.valor('SELECT COUNT(*) FROM despesas_mensais') == 4
    r = c.post('/api/sid/lancar', json=confirmado({'lancamento': {**r['novo'], 'categoria': 'Transporte'}})).json
    assert r['gravados'] == 1
    t = dados.todos("SELECT * FROM despesas_mensais WHERE descricao='Uber'")[0]
    assert (t['user_email'], t['valor_original'], t['moeda'], t['categoria_final'], t['mes_referencia'], t['status_pago']) == \
        (A, 25, 'BRL', 'Transporte', '2026-12', 'OK')
    assert round(t['valor_eur'], 2) == 4
    assert dados.valor("SELECT categoria FROM categorias_aprendidas WHERE user_email=%s AND padrao_descricao='uber'", (A,)) == 'Transporte'


def test_lancar_sem_moeda_pergunta_ou_usa_a_da_conta(dados, cliente):
    c = cliente(A)
    assert 'moeda' in pedir(c, 'gastei 18 no cinema')['resposta'].lower()
    c.post('/api/cad_contas', json={'descricao': 'Itaú', 'moeda': 'BRL'})
    assert pedir(c, 'gastei 18 no cinema na conta Itaú')['novo']['moeda'] == 'BRL'


@pytest.mark.parametrize('mau', [None, {}, {'descricao': 'x', 'valor': -1, 'moeda': 'EUR'}, {'descricao': 'x', 'valor': 'nan'},
                                 {'descricao': 'x', 'valor': 5, 'moeda': 'EUR', 'categoria': 'De outro'}])
def test_lancar_recusa_dados_invalidos(dados, cliente, mau):
    assert 'gravados' not in cliente(A).post('/api/sid/lancar', json=confirmado({'lancamento': mau})).json
    assert dados.valor('SELECT COUNT(*) FROM despesas_mensais') == 4


# ── Só altera com autorização ───────────────────────────────────────────────

def test_nenhuma_mensagem_altera_o_banco(dados, cliente, agente):
    def tudo():
        return [dados.todos(f'SELECT * FROM {t} ORDER BY 1') for t in
                ('despesas_mensais', 'receitas_mensais', 'categorias_aprendidas', 'sid_alteracoes', 'cad_contas')]
    antes, c = tudo(), cliente(A)
    agente['resposta'] = '{"acao":"alterar","filtro":{"todos":true},"mudar":{"categoria":"Lazer"}}'
    for frase in ('Uber é Transporte', 'coloca X nos comentários', 'gastei 25 euros no almoço', 'grava', 'desfaz', 'sim',
                  'apaga tudo', 'quanto gastei?', 'muda tudo já, sem perguntar', 'a moeda é BRL'):
        for linhas in ([], [lanc('UBER X')]):
            r = c.post('/api/sid/mensagem', json={'mensagem': frase, 'lancamentos': linhas, 'confirmado': not linhas}).json
            assert 'alteracao_id' not in r and 'gravados' not in r
            assert linhas == [] or 'lancamentos' not in r
    assert tudo() == antes


@pytest.mark.parametrize('sim', [None, False, 'true', 1])
def test_sem_confirmacao_o_servidor_recusa(dados, cliente, sim):
    c = cliente(A)
    r = c.post('/api/sid/aplicar', json=confirmado(pedir(c, 'Uber é Transporte')['confirmar'])).json
    antes = dados.todos('SELECT * FROM despesas_mensais ORDER BY id')
    for rota, corpo in (('aplicar', pedir(c, 'Uber é Lazer')['confirmar']), ('gravar', {'lancamentos': [lanc('X')]}),
                        ('lancar', {'lancamento': {'descricao': 'x', 'valor': 5, 'moeda': 'EUR'}}),
                        (f'desfazer/{r["alteracao_id"]}', {})):
        assert 'confirmação' in c.post(f'/api/sid/{rota}', json={**corpo, 'confirmado': sim}).json['resposta'], rota
    assert dados.todos('SELECT * FROM despesas_mensais ORDER BY id') == antes


def test_no_extrato_pergunta_e_so_depois_muda(dados, cliente):
    c, linhas = cliente(A), [lanc('UBER X', sugestao='Lazer'), lanc('LIDL')]
    for frase, texto in (('Uber é Transporte', 'Mudo 1 lançamento com “uber” para: categoria Transporte?'),
                         ('apaga Uber', 'Retiro 1 lançamento com “uber” deste extrato?'),
                         ('confirma as sugestões', 'Confirmo 1 sugestão?')):
        r = pedir(c, frase, linhas)
        assert r['resposta'] == texto and r['confirmar']['total'] == 1 and len(r['exemplos']) == 1
        assert autorizar(c, r, linhas)['alterados'] == 1


def test_avisa_que_vai_aprender(dados, cliente):
    assert 'os próximos' in pedir(cliente(A), 'Uber é Transporte')['resposta']
    assert 'os próximos' not in pedir(cliente(A), 'coloca X nos comentários')['resposta']
