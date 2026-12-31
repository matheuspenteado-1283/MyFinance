"""As áreas do MyFinance que o agente vê e altera, com as regras de cada tela.

O agente só conhece os campos daqui. O que não está nesta lista (senhas, dados de acesso, agência e número das contas,
e-mail do usuário) nunca sai do app. Tudo é lido e escrito só para o usuário da sessão.
"""
import math
import re
from typing import NamedTuple

from db.connection import get_connection
from modules.budget.db import MONTHS
from modules.extratos.categorizer import NAO_CATEGORIZADO
from modules.extratos.categorizer import _normalizar as normalizar_texto
from modules.extratos.converter import _data, _numero
from modules.extratos.moeda import normalizar as normalizar_moeda

from .consultas import dia_local


class Invalido(ValueError):
    """O texto volta ao agente, para ele corrigir ou perguntar ao usuário."""


class Campo(NamedTuple):
    rotulo: str
    tipo: str = 'texto'      # texto, numero, dinheiro, inteiro, data, mes, moeda, sim_nao, categoria, conta, opcao, posicao
    nota: str = ''
    editavel: bool = True
    opcoes: tuple = ()


class Area(NamedTuple):
    titulo: str
    tabela: str
    campos: dict
    rotulo: tuple                 # campos que identificam a linha para o usuário
    obrigatorios: tuple = ()
    unicos: tuple = ()
    moeda: str = None             # campo com a moeda dos valores
    calcular: object = None       # preenche o que as telas calculam
    filhos: str = None            # área apagada junto
    origem: str = None            # FROM, quando não é só a tabela
    nota: str = ''


def _num(v):
    try:
        v = float(str(v).replace(',', '.')) if v not in (None, '') else 0.0
    except ValueError:
        return 0.0
    return v if math.isfinite(v) else 0.0


# ── O que as telas calculam sozinhas ─────────────────────────────────────────

def _em_eur(novo, mudou, cotar, valor, moeda, cambio, eur, data='data'):
    if not {valor, moeda, data} & mudou:
        return
    if {moeda, data} & mudou or not novo.get(cambio):
        novo[cambio] = cotar(novo.get(data) or 'latest', novo.get(moeda))
    novo[eur] = None if novo[cambio] is None else round(_num(novo.get(valor)) * novo[cambio], 2)


def _divisao(novo, mudou, antes, p1, p2):
    if not {'valor_original', p1, p2} & mudou:
        return False
    valor = abs(_num(novo.get('valor_original')))
    if p1 in mudou and p2 not in mudou:
        novo[p2] = round(valor - _num(novo[p1]), 2)
    elif p2 in mudou and p1 not in mudou:
        novo[p1] = round(valor - _num(novo[p2]), 2)
    elif p1 not in mudou:
        total = _num(antes.get(p1)) + _num(antes.get(p2)) if antes else 0
        novo[p1] = round(valor * (_num(antes.get(p1)) / total if total else 1), 2)
        novo[p2] = round(valor - novo[p1], 2)
    return True


def _receita_pela_categoria(novo, mudou, campo, ctx):
    if campo in mudou and 'receita' not in mudou:
        so_despesa, so_receita = novo[campo] in ctx['despesas'], novo[campo] in ctx['receitas']
        if so_despesa != so_receita:
            novo['receita'] = so_receita


def _despesa(novo, mudou, antes, ctx, cotar):
    if not antes:
        novo['mes_referencia'] = novo.get('mes_referencia') or novo['data'][:7]
        novo['categoria_final'] = novo.get('categoria_final') or NAO_CATEGORIZADO
        novo['receita'] = novo.get('receita') or False
    _receita_pela_categoria(novo, mudou, 'categoria_final', ctx)
    _em_eur(novo, mudou, cotar, 'valor_original', 'moeda', 'cambio_eur', 'valor_eur')
    if _divisao(novo, mudou, antes, 'usr1', 'usr2'):
        resto = round(abs(abs(_num(novo.get('valor_original'))) - _num(novo['usr1']) - _num(novo['usr2'])), 2)
        novo['diferenca_original'], novo['status_pago'] = resto, 'OK' if resto < 0.01 else 'NOK'


def _extrato(novo, mudou, antes, ctx, cotar):
    if 'categoria' in mudou:
        novo.update(sugestao=None, mudou=True, origem='escolha')
        _receita_pela_categoria(novo, mudou, 'categoria', ctx)
    _em_eur(novo, mudou, cotar, 'valor_original', 'moeda', 'cambio', 'valor_eur')
    if antes.get('pag1') is not None or {'pag1', 'pag2'} & mudou:
        _divisao(novo, mudou, antes, 'pag1', 'pag2')


def _receita(novo, mudou, antes, ctx, cotar):
    if antes and antes.get('despesa_mensal_id'):
        raise Invalido('Esta receita é cópia de um lançamento de Despesas Mensais: altere-o na área "despesas", com o id '
                       f'{antes["despesa_mensal_id"]}.')
    if not antes:
        novo['mes_referencia'] = novo.get('mes_referencia') or novo['data'][:7]
    _em_eur(novo, mudou, cotar, 'valor_original', 'moeda_original', 'cotacao', 'valor_eur')
    if {'valor_original', 'moeda_original', 'data'} & mudou:
        brl = cotar(novo['data'], 'BRL') if novo['moeda_original'] != 'BRL' and novo['valor_eur'] is not None else None
        novo['valor_brl'] = novo['valor_original'] if novo['moeda_original'] == 'BRL' \
            else round(novo['valor_eur'] / brl, 2) if brl else None


def _posicao(novo, mudou, antes, ctx, cotar):
    if not antes:
        novo['ativo'] = novo.get('ativo', True)


def _reserva(novo, mudou, antes, ctx, cotar):
    _posicao(novo, mudou, antes, ctx, cotar)
    _em_eur(novo, mudou, cotar, 'valor_investido_inicial', 'moeda', 'cambio_eur_inicio', 'valor_investido_inicial_eur',
            'data_inicio')


def _reserva_mensal(novo, mudou, antes, ctx, cotar):
    valores = ('valor_mercado', 'aporte_mes', 'resgate_mes')
    if not {*valores, 'mes_referencia', 'posicao_id'} & mudou:
        return
    if not antes or {'mes_referencia', 'posicao_id'} & mudou or not novo.get('cambio_eur'):
        novo['cambio_eur'] = cotar(f'{novo["mes_referencia"]}-01', ctx['moeda_da_posicao'].get(novo['posicao_id']) or 'BRL')
        if novo['cambio_eur'] is None:
            raise Invalido('Não há cotação agora para esta moeda, e as reservas precisam dela. Peça ao usuário para tentar mais tarde.')
    for v in valores:
        novo[f'{v}_eur'] = round(_num(novo.get(v)) * novo['cambio_eur'], 2)


# ── As áreas ─────────────────────────────────────────────────────────────────

def _calculado(rotulo, tipo='dinheiro'):
    return Campo(rotulo, tipo, 'calculado', False)


_GRAVADO = Campo('Gravado em', 'data', 'dia em que entrou no app; "lançado em" costuma ser este', False)
_MENSAL = {
    'posicao_id': Campo('Posição', 'posicao', 'id da posição'),
    'posicao': Campo('Posição', 'texto', 'nome da posição', False),
    'moeda': Campo('Moeda', 'moeda', 'da posição', False),
    'mes_referencia': Campo('Mês', 'mes'),
    'valor_mercado': Campo('Valor de mercado', 'dinheiro'),
    'aporte_mes': Campo('Aporte', 'dinheiro'),
    'resgate_mes': Campo('Resgate', 'dinheiro'),
    'taxa_mes': Campo('Taxa', 'dinheiro'),
    'gravado_em': _GRAVADO,
}


def _mensal(titulo, tabela, posicoes, tipo, calcular=None):
    return Area(titulo, tabela, _MENSAL, ('posicao', 'mes_referencia', 'valor_mercado'), ('posicao_id', 'mes_referencia'),
                ('posicao_id', 'mes_referencia'), 'moeda', calcular,
                origem=f"(SELECT m.*, p.moeda, CONCAT_WS(' ', p.{tipo}, p.banco) AS posicao FROM {tabela} m "
                       f'JOIN {posicoes} p ON p.id = m.posicao_id AND p.user_email = m.user_email) t')


AREAS = {
    'despesas': Area('Despesas Mensais', 'despesas_mensais', {
        'data': Campo('Data', 'data', 'dia da compra'),
        'descricao': Campo('Descrição'),
        'valor_original': Campo('Valor', 'dinheiro', 'na moeda da despesa'),
        'moeda': Campo('Moeda', 'moeda'),
        'cambio_eur': _calculado('Câmbio', 'numero'),
        'valor_eur': _calculado('Valor em EUR'),
        'usr1': Campo('Parte do 1.º pagador', 'dinheiro'),
        'usr2': Campo('Parte do 2.º pagador', 'dinheiro'),
        'status_pago': Campo('Situação', nota='OK, NOK ou Pendente'),
        'categoria_final': Campo('Categoria', 'categoria'),
        'receita': Campo('Receita', 'sim_nao', 'true se for dinheiro que entrou'),
        'conta_bancaria': Campo('Conta', 'conta'),
        'mes_referencia': Campo('Período', 'mes'),
        'comentarios': Campo('Comentários'),
        'gravado_em': _GRAVADO,
    }, ('descricao', 'data', 'valor_original'), ('data', 'descricao', 'valor_original', 'moeda'), (), 'moeda', _despesa,
        nota='todos os lançamentos, também as entradas (receita=true)'),
    'receitas': Area('Receitas Mensais', 'receitas_mensais', {
        'data': Campo('Data', 'data'),
        'tipo_receita': Campo('Tipo', 'categoria'),
        'valor_original': Campo('Valor', 'dinheiro'),
        'moeda_original': Campo('Moeda', 'moeda'),
        'cotacao': _calculado('Câmbio', 'numero'),
        'valor_eur': _calculado('Valor em EUR'),
        'valor_brl': _calculado('Valor em BRL'),
        'conta_bancaria': Campo('Conta', 'conta'),
        'mes_referencia': Campo('Período', 'mes'),
        'comentarios': Campo('Comentários'),
        'pagador_usr': Campo('Pagador', 'opcao', opcoes=('usr1', 'usr2')),
        'despesa_mensal_id': Campo('Despesa ligada', 'inteiro', 'se tiver, é cópia dessa linha de despesas', False),
        'gravado_em': _GRAVADO,
    }, ('tipo_receita', 'data', 'valor_original'), ('data', 'tipo_receita', 'valor_original', 'moeda_original'), (),
        'moeda_original', _receita),
    'planejamento': Area('Planejamento', 'budget_items', {
        'ano': Campo('Ano', 'inteiro'),
        'tipo': Campo('Tipo', 'opcao', opcoes=('despesa', 'receita')),
        'categoria_nome': Campo('Categoria', 'categoria'),
        'tipo_categoria': Campo('Tipo de categoria'),
        'moeda': Campo('Moeda', 'moeda'),
        **{f'valor_{m}': Campo(m.capitalize(), 'dinheiro') for m in MONTHS},
        'variacao_mensal_pct': Campo('Variação mensal %', 'numero'),
        'variacao_anual_pct': Campo('Variação anual %', 'numero'),
    }, ('categoria_nome', 'ano', 'tipo'), ('ano', 'tipo', 'categoria_nome', 'moeda'), ('ano', 'tipo', 'categoria_nome'), 'moeda',
        nota='uma linha por categoria e ano, com um valor por mês'),
    'investimentos': Area('Investimentos', 'investimentos_posicoes', {
        'tp_investimento': Campo('Tipo'),
        'banco': Campo('Banco'),
        'moeda': Campo('Moeda', 'moeda'),
        'data_inicio': Campo('Início', 'data'),
        'valor_investido_inicial': Campo('Valor inicial', 'dinheiro'),
        'ativo': Campo('Ativo', 'sim_nao'),
        'gravado_em': _GRAVADO,
    }, ('tp_investimento', 'banco', 'valor_investido_inicial'), ('tp_investimento', 'banco', 'moeda'), (), 'moeda', _posicao,
        'investimentos_mensal', nota='as posições; a evolução está em investimentos_mensal'),
    'investimentos_mensal': _mensal('Investimentos, evolução mensal', 'investimentos_mensal', 'investimentos_posicoes', 'tp_investimento'),
    'reservas': Area('Reservas', 'reservas_posicoes', {
        'tp_reserva': Campo('Tipo'),
        'banco': Campo('Banco'),
        'moeda': Campo('Moeda', 'moeda'),
        'data_inicio': Campo('Início', 'data'),
        'valor_investido_inicial': Campo('Valor inicial', 'dinheiro'),
        'valor_investido_inicial_eur': _calculado('Valor inicial em EUR'),
        'cambio_eur_inicio': _calculado('Câmbio inicial', 'numero'),
        'ativo': Campo('Ativo', 'sim_nao'),
        'gravado_em': _GRAVADO,
    }, ('tp_reserva', 'banco', 'valor_investido_inicial'), ('tp_reserva', 'banco', 'moeda'), (), 'moeda', _reserva, 'reservas_mensal'),
    'reservas_mensal': _mensal('Reservas, evolução mensal', 'reservas_mensal', 'reservas_posicoes', 'tp_reserva', _reserva_mensal),
    'trader': Area('Trader', 'trader_positions', {
        'periodo': Campo('Período', 'mes'),
        'conta_bancaria': Campo('Conta', 'conta'),
        'symbol': Campo('Ativo'),
        'type': Campo('Tipo', 'opcao', opcoes=('Buy', 'Sell')),
        'volume': Campo('Volume', 'numero'),
        'open_time': Campo('Abertura', nota='AAAA-MM-DD HH:MM'),
        'open_price': Campo('Preço de abertura', 'numero'),
        'close_time': Campo('Fecho', nota='AAAA-MM-DD HH:MM'),
        'close_price': Campo('Preço de fecho', 'numero'),
        'sl': Campo('Stop loss', 'numero'),
        'tp': Campo('Take profit', 'numero'),
        'margin': Campo('Margem', 'numero'),
        'commission': Campo('Comissão', 'numero'),
        'swap': Campo('Swap', 'numero'),
        'rollover': Campo('Rollover', 'numero'),
        'gross_pl': Campo('Resultado bruto', 'numero'),
        'gravado_em': _GRAVADO,
    }, ('symbol', 'close_time', 'gross_pl'), ('periodo', 'symbol', 'type'), nota='uma linha por operação; a moeda é a da conta'),
    'impostos': Area('Impostos', 'lcto_impostos', {
        'mes_ano': Campo('Mês de referência', 'mes'),
        'tp_imposto': Campo('Imposto'),
        'moeda_faturado': Campo('Moeda do faturado', 'moeda'),
        'valor_faturado': Campo('Valor faturado', 'dinheiro'),
        'valor_imposto': Campo('Valor do imposto', 'dinheiro', 'na moeda de pagamento'),
        'moeda_pagamento': Campo('Moeda do pagamento', 'moeda'),
        'pagamento': Campo('Pagamento'),
        'pagamento_mes_ano': Campo('Mês do pagamento', 'mes'),
        'desconto_iva': Campo('Desconto de IVA', 'dinheiro'),
        'gravado_em': _GRAVADO,
    }, ('tp_imposto', 'mes_ano', 'valor_imposto'), ('mes_ano', 'tp_imposto', 'valor_imposto'), (), 'moeda_pagamento'),
    'emprestimos': Area('Empréstimos', 'lcto_emprestimos', {
        'tipo': Campo('Tipo', 'opcao', opcoes=('Empréstimo', 'Pagamento', 'Abatimento')),
        'beneficiario': Campo('Beneficiário'),
        'valor_operacao': Campo('Valor', 'dinheiro'),
        'moeda_emp': Campo('Moeda', 'moeda'),
        'data_emprestimo': Campo('Data do empréstimo', 'data'),
        'data_operacao': Campo('Data da operação', 'data'),
        'obs': Campo('Observações'),
        'status': Campo('Situação', 'opcao', opcoes=('Ativo', 'Quitado')),
        'gravado_em': _GRAVADO,
    }, ('beneficiario', 'tipo', 'valor_operacao'), ('tipo', 'beneficiario', 'valor_operacao', 'moeda_emp', 'data_operacao'), (), 'moeda_emp'),
    'categorias_despesa': Area('Categorias de despesa', 'cad_despesas', {
        'despesa': Campo('Categoria'),
        'tipo_despesa': Campo('Tipo'),
        'fator_divisao': Campo('Fator de divisão', 'inteiro'),
        'prioridade': Campo('Prioridade'),
    }, ('despesa',), ('despesa',), ('despesa',)),
    'categorias_receita': Area('Categorias de receita', 'cad_receitas', {'descricao': Campo('Categoria')},
                               ('descricao',), ('descricao',), ('descricao',)),
    'contas': Area('Contas', 'cad_contas', {'descricao': Campo('Conta'), 'moeda': Campo('Moeda', 'moeda')},
                   ('descricao',), ('descricao',), ('descricao',), nota='sem senhas nem números, que não estão disponíveis'),
    'tipos_investimento': Area('Tipos de investimento', 'cad_investimentos', {'descricao': Campo('Tipo')},
                               ('descricao',), ('descricao',), ('descricao',)),
    'tipos_imposto': Area('Tipos de imposto', 'tb_tipo_imposto', {
        'tp_imposto': Campo('Imposto'), 'alq_imposto': Campo('Alíquota %', 'numero'), 'pagamento': Campo('Pagamento'),
    }, ('tp_imposto',), ('tp_imposto',), ('tp_imposto',)),
}

EXTRATO = Area('Extrato aberto', None, {
    'data': Campo('Data', 'data'),
    'descricao': Campo('Descrição'),
    'valor_original': Campo('Valor', 'dinheiro'),
    'moeda': Campo('Moeda', 'moeda'),
    'valor_eur': _calculado('Valor em EUR'),
    'categoria': Campo('Categoria', 'categoria'),
    'sugestao': Campo('Sugestão', nota='categoria sugerida, por confirmar', editavel=False),
    'receita': Campo('Receita', 'sim_nao'),
    'conta_bancaria': Campo('Conta', 'conta'),
    'periodo': Campo('Período', 'mes'),
    'comentarios': Campo('Comentários'),
    'pag1': Campo('Parte do 1.º pagador', 'dinheiro'),
    'pag2': Campo('Parte do 2.º pagador', 'dinheiro'),
}, ('descricao', 'data', 'valor_original'), (), (), 'moeda', _extrato)


# ── Ler ──────────────────────────────────────────────────────────────────────

def _bonito(v, tipo):
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if tipo in ('numero', 'dinheiro'):
        return _num(v) if v not in (None, '') else None
    if tipo == 'sim_nao':
        return bool(v)
    return v


def ler(user, area, fuso=0):
    """Linhas do usuário, como o agente as vê. `_banco` guarda os valores tal como estão gravados."""
    a = AREAS[area]
    conn = get_connection()
    try:
        linhas = conn.execute(f'SELECT * FROM {a.origem or a.tabela} WHERE user_email=%s ORDER BY id', (user,)).fetchall()
    finally:
        conn.close()
    saida = []
    for r in map(dict, linhas):
        t = {'id': r['id'], **{c: _bonito(r.get(c), d.tipo) for c, d in a.campos.items() if c != 'gravado_em'}}
        if 'gravado_em' in a.campos:
            t['gravado_em'] = dia_local(r.get('criado_em'), fuso)
        t['_banco'] = r
        saida.append(t)
    return saida


def ler_extrato(linhas):
    return [{**t, '_banco': t} for t in linhas]


# ── Validar ──────────────────────────────────────────────────────────────────

def _mes(v):
    m = re.fullmatch(r'(\d{4})-(\d{1,2})(?:-\d\d)?', v) or re.fullmatch(r'(?:\d\d/)?(\d{1,2})/(\d{4})', v)
    if not m:
        return None
    ano, mes = m.groups() if len(m.group(1)) == 4 else m.groups()[::-1]
    return f'{ano}-{int(mes):02d}' if 1 <= int(mes) <= 12 else None


def _da_lista(v, opcoes, nome):
    alvo = normalizar_texto(v)
    achada = next((o for o in opcoes if normalizar_texto(o) == alvo), None)
    if not achada:
        raise Invalido(f'“{v}” não existe em {nome}. Existem: {", ".join(opcoes) or "nenhuma"}.')
    return achada


def converter(area, campo, v, ctx, decimal=',', ordem='dma', ano=2026):
    """O valor pedido, no tipo do campo. Levanta Invalido com uma explicação."""
    d = area.campos.get(campo)
    if not d:
        raise Invalido(f'O campo "{campo}" não existe em {area.titulo}. Campos: {", ".join(area.campos)}.')
    if not d.editavel:
        raise Invalido(f'O campo "{campo}" não se altera: o MyFinance preenche-o sozinho.')
    if isinstance(v, (dict, list)):
        raise Invalido(f'Valor inválido em "{campo}".')
    texto = ' '.join(str(v).split()) if v is not None else ''
    if d.tipo == 'sim_nao':
        if isinstance(v, bool) or v in (0, 1):
            return bool(v)
        s = normalizar_texto(texto)
        if s not in ('sim', 's', 'true', 'nao', 'n', 'false'):
            raise Invalido(f'"{campo}" tem de ser true ou false.')
        return s in ('sim', 's', 'true')
    if not texto:
        if campo in area.obrigatorios:
            raise Invalido(f'"{campo}" não pode ficar vazio.')
        return NAO_CATEGORIZADO if d.tipo == 'categoria' else '' if d.tipo in ('texto', 'conta') else None
    if d.tipo in ('numero', 'dinheiro', 'inteiro', 'posicao'):
        if d.tipo == 'numero' and re.fullmatch(r'-?\d+[.,]\d+', texto):
            v = float(texto.replace(',', '.'))   # preços e taxas têm três ou mais casas: "1.085" não é mil
        n = _numero(v if isinstance(v, (int, float)) else texto, decimal)
        if not n or n[0] >= 1e12:
            raise Invalido(f'"{texto}" não é um número válido para "{campo}".')
        n = -n[0] if n[1] < 0 else n[0]
        if d.tipo in ('inteiro', 'posicao'):
            if n != int(n):
                raise Invalido(f'"{campo}" tem de ser um número inteiro.')
            n = int(n)
        if d.tipo == 'posicao' and n not in ctx['moeda_da_posicao']:
            raise Invalido(f'A posição {n} não existe. Consulte a área das posições para saber o id.')
        return n
    if d.tipo == 'data':
        r = _data(texto, ordem, ano)
    elif d.tipo == 'mes':
        r = _mes(texto)
    elif d.tipo == 'moeda':
        r = normalizar_moeda(texto)
    elif d.tipo == 'opcao':
        return _da_lista(texto, d.opcoes, f'"{campo}"')
    elif d.tipo == 'categoria':
        nomes = ctx['despesas'] + ctx['receitas']
        if normalizar_texto(texto) == normalizar_texto(NAO_CATEGORIZADO):
            return NAO_CATEGORIZADO
        # Sem lista no cadastro, valem as que o usuário escrever.
        return _da_lista(texto, nomes, 'categorias') if nomes else texto[:200]
    elif d.tipo == 'conta':
        return _da_lista(texto, ctx['contas'], 'contas') if ctx['contas'] else texto[:200]
    else:
        return texto[:500]
    if not r:
        raise Invalido(f'"{texto}" não serve para "{campo}" ({d.tipo}).')
    return r


def para_banco(area, campo, v):
    d = area.campos.get(campo)
    return int(v) if d and d.tipo == 'sim_nao' and area.tabela else v
