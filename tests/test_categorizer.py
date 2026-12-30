import pytest

from modules.extratos.categorizer import NAO_CATEGORIZADO, Categorizador

A, B = 'a@t.pt', 'b@t.pt'
DESP = ['Mercado', 'Saúde', 'Transporte', 'Lazer', 'Casa']


def cat(regras=(), historico=(), despesas=DESP, receitas=('Salário',)):
    """regras: (padrão, categoria). historico: (descrição, categoria, receita, vezes)."""
    return Categorizador(regras, historico, despesas, receitas)


def test_regra_igual_vence_o_historico():
    c = cat([('drogasil', 'Saúde')], [('DROGASIL', 'Mercado', False, 9)])
    assert c.classificar('  Drogasil ') == {'categoria': 'Saúde', 'origem': 'correcao', 'sugestao': None}


def test_regra_mais_longa_vence():
    c = cat([('continente', 'Mercado'), ('continente bom dia farmacia', 'Saúde')])
    assert c.classificar('CONTINENTE BOM DIA FARMACIA LX')['categoria'] == 'Saúde'
    assert c.classificar('COMPRA CONTINENTE PALMELA')['categoria'] == 'Mercado'


def test_historico_exato_vence_regra_contida():
    c = cat([('continente', 'Mercado')], [('Continente Farmacia', 'Saúde', False, 5)])
    assert c.classificar('CONTINENTE FARMACIA')['categoria'] == 'Saúde'


def test_regra_curta_nao_casa_dentro_de_outra_palavra():
    c = cat([('uber', 'Transporte'), ('a', 'Lazer')])
    assert c.classificar('HOTEL UBERLANDIA A')['categoria'] == NAO_CATEGORIZADO
    assert c.classificar('UBER *TRIP')['categoria'] == 'Transporte'


@pytest.mark.parametrize('certas,outras,origem', [(4, 1, 'historico'), (3, 2, 'sugestao'), (1, 0, 'historico')])
def test_limite_de_80_por_cento(certas, outras, origem):
    c = cat(historico=[('Viva Aveiro', 'Transporte', False, certas), ('viva aveiro', 'Lazer', False, outras)])
    r = c.classificar('VIVA AVEIRO')
    assert r['origem'] == origem
    if origem == 'historico':
        assert r['categoria'] == 'Transporte' and r['sugestao'] is None
    else:
        assert r['categoria'] == NAO_CATEGORIZADO and r['sugestao'] == 'Transporte'


def test_acentos_e_espacos_nao_contam():
    assert cat(historico=[('Farmácia  São João', 'Saúde', False, 1)]).classificar('FARMACIA SAO JOAO')['categoria'] == 'Saúde'


def test_categoria_apagada_e_ignorada():
    c = cat([('drogasil', 'Antiga')], [('Drogasil', 'Outra Antiga', False, 5)])
    assert c.classificar('Drogasil') == {'categoria': NAO_CATEGORIZADO, 'origem': 'nenhuma', 'sugestao': None}


def test_nao_categorizado_no_historico_nao_conta():
    c = cat(historico=[('Lidl', NAO_CATEGORIZADO, False, 9), ('Lidl', 'Mercado', False, 1)],
            despesas=DESP + [NAO_CATEGORIZADO])
    assert c.classificar('LIDL')['categoria'] == 'Mercado'


def test_descricao_parecida_so_sugere():
    c = cat(historico=[('Continente Palmela 1123', 'Mercado', False, 3)])
    assert c.classificar('COMPRA CONTINENTE PALMELA 9987') == \
        {'categoria': NAO_CATEGORIZADO, 'origem': 'sugestao', 'sugestao': 'Mercado'}


@pytest.mark.parametrize('nova', ['TRF 88231', 'TRANSFERENCIA MB WAY 999', 'COMPRA CARTAO 1234', 'PIX ENVIADO'])
def test_palavras_genericas_nao_bastam_para_sugerir(nova):
    c = cat(historico=[('TRF 12345', 'Casa', False, 3), ('TRANSFERENCIA MB WAY 111', 'Lazer', False, 3),
                       ('COMPRA CARTAO 9999', 'Mercado', False, 3), ('PIX ENVIADO JOANA', 'Casa', False, 3)])
    assert c.classificar(nova)['origem'] == 'nenhuma'


def test_despesa_e_receita_nao_se_misturam():
    c = cat([('empresa x', 'Salário')], [('Empresa X', 'Salário', True, 5)])
    assert c.classificar('EMPRESA X', receita=True)['categoria'] == 'Salário'
    assert c.classificar('EMPRESA X', receita=False)['categoria'] == NAO_CATEGORIZADO


def test_sem_lista_de_categorias_aceita_o_que_o_usuario_usou():
    assert cat([('lidl', 'Mercado')], despesas=[]).classificar('lidl')['categoria'] == 'Mercado'


@pytest.mark.parametrize('vazia', ['', None, '   '])
def test_descricao_vazia(vazia):
    assert cat([('lidl', 'Mercado')]).classificar(vazia)['origem'] == 'nenhuma'


def test_so_usa_dados_do_proprio_usuario(db):
    db.categorias(A, 'Mercado', 'Saúde')
    db.categorias(B, 'Mercado', 'Saúde')
    db.despesa(B, 'LIDL', 'Mercado')
    db.exec("INSERT INTO categorias_aprendidas (padrao_descricao, categoria, user_email) VALUES ('drogasil','Saúde',%s)", (B,))
    assert Categorizador.do_usuario(A).classificar('LIDL')['origem'] == 'nenhuma'
    assert Categorizador.do_usuario(A).classificar('DROGASIL')['origem'] == 'nenhuma'
    assert Categorizador.do_usuario(B).classificar('LIDL')['origem'] == 'historico'
    assert Categorizador.do_usuario(B).classificar('DROGASIL')['origem'] == 'correcao'


def test_uma_ligacao_ao_banco_por_importacao(db, monkeypatch):
    import modules.extratos.categorizer as m
    abertas = []
    original = m.get_connection
    monkeypatch.setattr(m, 'get_connection', lambda: abertas.append(1) or original())
    c = Categorizador.do_usuario(A)
    for i in range(50):
        c.classificar(f'loja {i}')
    assert len(abertas) == 1


def test_receita_sem_lista_nao_recebe_categoria_de_despesa():
    c = cat([('loja', 'Mercado')], receitas=[])
    assert c.classificar('loja', receita=True)['categoria'] == NAO_CATEGORIZADO
