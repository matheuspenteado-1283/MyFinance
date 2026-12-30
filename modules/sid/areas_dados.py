"""Responde às perguntas sobre o resto do app, com as mesmas contas das telas. Só lê, e nada sai do app."""
import re

from db.connection import get_connection
from exchange_api import cotacao_ou_none
from modules.budget.db import MONTHS, get_budget_items, get_comparativo
from modules.cadastros.db.tipo_imposto import get_all_tipo_imposto
from modules.dashboard.db import (
    _cash_balance_until, _monthly_expenses, _monthly_revenues, _to_float, get_dashboard_cashflow,
)
from modules.emprestimos.db import get_all_lcto_emprestimos
from modules.impostos.db import get_all_lcto_impostos
from modules.investimentos import db as investimentos_db
from modules.reservas import db as reservas_db
from modules.trader.db import get_all_trader_positions

from . import db
from .consultas import dinheiro as _dinheiro
from .operacoes import _contem, _entre, _fora, mes_br, normalizar_texto, plural

_MOSTRAR = 12


def responder(user, op, ctx, hoje):
    return _RESPOSTAS[op['area']](user, op, ctx, hoje)


# ── Peças comuns ─────────────────────────────────────────────────────────────

def dinheiro(moeda, valor):
    # -0,00 aparece quando a soma dá um resto de arredondamento.
    return _dinheiro(moeda, round(valor, 2) + 0.0).replace('sem moeda ', '')


def _pct(parte, todo):
    return f'{parte / todo * 100:.0f}%' if todo else ''


def _por_moeda(pares):
    soma = {}
    for moeda, valor in pares:
        soma[moeda] = soma.get(moeda, 0.0) + _to_float(valor)
    return soma


def _valores(pares):
    """Uma soma por moeda. As moedas nunca se misturam."""
    soma = _por_moeda(pares)
    return ' e '.join(dinheiro(m, v) for m, v in sorted(soma.items(), key=lambda x: -abs(x[1]))) or dinheiro('EUR', 0)


def _em_eur(pares):
    """Total em EUR à cotação de hoje, ou None se faltar alguma."""
    total = 0.0
    for moeda, valor in _por_moeda(pares).items():
        if not valor:
            continue
        cambio = 1.0 if moeda == 'EUR' else moeda and cotacao_ou_none('latest', moeda)
        if not cambio:
            return None
        total += valor * cambio
    return total


def _valores_e_total(pares):
    texto = _valores(pares)
    if set(_por_moeda(pares)) <= {'EUR'}:
        return texto
    total = _em_eur(pares)
    return texto + (' (sem cotação agora para o total em EUR)' if total is None
                    else f' (ao todo, {dinheiro("EUR", total)} à cotação de hoje)')


def _lista(texto, itens):
    r = {'resposta': texto}
    if itens:
        r['consulta'] = {'grupos': itens[:_MOSTRAR], 'mais': max(len(itens) - _MOSTRAR, 0)}
    return r


def _escolher(linhas, op, onde, *campos):
    """(linhas com o nome procurado, aviso). Se o nome não existir, mostra tudo e di-lo."""
    f = op['filtro']
    nome = normalizar_texto(f.get('texto') or f.get('categoria') or f.get('conta'))
    if not nome:
        return linhas, ''
    rotulos = [(t, normalizar_texto(' '.join(str(t.get(c) or '') for c in campos))) for t in linhas]
    achadas = [t for t, r in rotulos if _contem(nome, r)]
    if not achadas:
        palavras = [p for p in nome.split() if len(p) >= 3]
        achadas = [t for t, r in rotulos if palavras and all(_contem(p, r) for p in palavras)]
    if achadas or not linhas:
        return achadas, ''
    return linhas, f'Não encontrei “{nome}” em {onde}, por isso mostro tudo. '


def _dias_em_mes(f, hoje):
    """(mês, aviso): onde os dados são mensais, "esta semana" responde-se com o mês, e isso é dito."""
    if f.get('mes'):
        return f['mes'], ''
    if f.get('ate') or f.get('de'):
        return (f.get('ate') or f['de'])[:7], 'Estes dados são mensais. '
    return None, ''


# ── Planejamento ─────────────────────────────────────────────────────────────

def _planejamento(user, op, ctx, hoje):
    f = op['filtro']
    if f.get('ano'):
        return _planejamento_do_ano(user, op)
    mes, aviso = _dias_em_mes(f, hoje)
    mes = mes or hoje.isoformat()[:7]
    linhas = get_comparativo(user, mes)
    if not linhas:
        return {'resposta': f'Não há planejamento para {mes[:4]}. Pode criá-lo em Planejamento.'}
    linhas, nada = _escolher(linhas, op, 'Planejamento', 'categoria_nome')
    procurou = bool(f.get('texto') or f.get('categoria')) and not nada
    linhas = [t for t in linhas if f.get('tipo') in (None, t['tipo'])] or linhas
    for t in linhas:
        t['valor_budget'], t['valor_real'] = _to_float(t['valor_budget']), _to_float(t['valor_real'])
    nota = f'O gasto conta só a parte de {ctx["pagadores"][0]}, como na tela Planejamento.'
    if procurou and len(linhas) == 1:
        t = linhas[0]
        return {'resposta': f'{aviso}{t["categoria_nome"]} em {mes_br(mes)}: {_comparar(t["tipo"], [t])}'
                            + (f' {nota}' if t['tipo'] == 'despesa' else '')}
    partes = []
    for tipo, nome in (('despesa', 'Despesas'), ('receita', 'Receitas')):
        do_tipo = [t for t in linhas if t['tipo'] == tipo]
        if do_tipo:
            partes.append(f'{nome} de {mes_br(mes)}: {_comparar(tipo, do_tipo)}')
    mostrar = [t for t in linhas if t['tipo'] == 'despesa'] or linhas
    mostrar = sorted((t for t in mostrar if t['valor_budget'] or t['valor_real']),
                     key=lambda t: t['valor_budget'] - t['valor_real'])
    if any(t['tipo'] == 'despesa' for t in linhas):
        partes.append('Contam só as categorias planejadas. ' + nota)
    return _lista(aviso + nada + ' '.join(partes), [{
        'nome': t['categoria_nome'], 'valor': round(t['valor_real'], 2), 'moeda': 'EUR',
        'detalhe': ' · '.join(p for p in (f'planejado {dinheiro("EUR", t["valor_budget"])}',
                                          _pct(t['valor_real'], t['valor_budget'])) if p)} for t in mostrar])


def _comparar(tipo, linhas):
    previsto, real = sum(t['valor_budget'] for t in linhas), sum(t['valor_real'] for t in linhas)
    falta = round(previsto - real, 2)
    feito, sobra, passou = (('gasto', 'Ainda pode gastar', 'Passou') if tipo == 'despesa'
                            else ('recebido', 'Falta receber', 'Recebeu a mais'))
    pct = _pct(real, previsto)
    texto = f'planejado {dinheiro("EUR", previsto)}, {feito} {dinheiro("EUR", real)}{f" ({pct})" if pct else ""}. '
    if falta == 0:
        return texto + 'Está exatamente no planejado.'
    if falta > 0:
        return texto + f'{sobra} {dinheiro("EUR", falta)}.'
    return texto + f'{passou} {dinheiro("EUR", -falta)}{" do planejado" if tipo == "despesa" else ""}.'


def _planejamento_do_ano(user, op):
    f, ano = op['filtro'], int(op['filtro']['ano'])
    linhas = [{**t, 'total': sum(_to_float(t[f'valor_{m}']) for m in MONTHS)}
              for tipo in ('despesa', 'receita') if f.get('tipo') in (None, tipo)
              for t in get_budget_items(user, ano, tipo)]
    if not linhas:
        return {'resposta': f'Não há planejamento para {ano}. Pode criá-lo em Planejamento.'}
    linhas, nada = _escolher(linhas, op, 'Planejamento', 'categoria_nome')
    totais = [f'{nome} {dinheiro("EUR", sum(t["total"] for t in linhas if t["tipo"] == tipo))}'
              for tipo, nome in (('despesa', 'despesas'), ('receita', 'receitas')) if any(t['tipo'] == tipo for t in linhas)]
    linhas.sort(key=lambda t: -t['total'])
    return _lista(f'{nada}Planejado para {ano}: {" e ".join(totais)}. Para comparar com o real, pergunte por um mês.',
                  [{'nome': t['categoria_nome'], 'valor': round(t['total'], 2), 'moeda': 'EUR',
                    'detalhe': t['tipo']} for t in linhas])


# ── Investimentos e reservas ─────────────────────────────────────────────────

def _investimentos(user, op, ctx, hoje):
    posicoes = investimentos_db.get_all_posicoes(user)
    return _carteira(posicoes, op, hoje, 'Investimentos', 'tp_investimento', investimentos_db.get_mensal,
                     'Não há investimentos cadastrados.')


def _reservas(user, op, ctx, hoje):
    todas = reservas_db.get_all_posicoes(user)
    proprias = [p for p in todas if p['origem'] == 'manual']
    r = _carteira(proprias, op, hoje, 'Reservas', 'tp_reserva', reservas_db.get_mensal, 'Não há reservas próprias cadastradas.')
    outras = [p for p in todas if p['origem'] != 'manual']
    if outras and not (op['filtro'].get('texto') or _dias_em_mes(op['filtro'], hoje)[0]):
        # A tela Reservas soma também os investimentos: di-lo, para os números baterem certo.
        r['resposta'] += (' A tela Reservas soma ainda os seus investimentos: '
                          f'{_valores([(p["moeda"], p["valor_atual"]) for p in outras])}.')
        if any(p.get('sem_cotacao') for p in outras):
            r['resposta'] += ' O total em EUR está incompleto, porque falta uma cotação.'
        else:
            total = sum(_to_float(p.get('valor_atual_eur')) for p in todas)
            r['resposta'] += f' Com eles, são {dinheiro("EUR", total)}.'
    return r


def _carteira(posicoes, op, hoje, onde, campo_tipo, historico, vazio):
    if not posicoes:
        return {'resposta': vazio}
    f = op['filtro']
    posicoes, aviso = _escolher(posicoes, op, onde, campo_tipo, 'banco')
    for p in posicoes:
        p['moeda'] = (p.get('moeda') or 'BRL').upper()
    # "Hoje" é o valor atual. Um ano ou uma semana não existem aqui, só meses.
    if not f.get('mes') and f.get('de') == hoje.isoformat():
        mes = None
    else:
        mes, mensal = _dias_em_mes(f, hoje)
        aviso += mensal
    if f.get('ano'):
        aviso += f'Em {onde} consulto o valor atual ou um mês, por exemplo “em {mes_br(hoje.isoformat()[:7])}”. '
    if mes:
        return _carteira_no_mes(posicoes, mes, onde, campo_tipo, historico, aviso)

    grupos = {}
    for p in posicoes:
        tipo, banco = p.get(campo_tipo) or 'Sem tipo', p.get('banco') or 'Sem banco'
        chave = {'tipo': tipo, 'conta': banco, 'moeda': p['moeda']}.get(op.get('por'), p['id'])
        g = grupos.setdefault((chave, p['moeda']), {
            'nome': chave if isinstance(chave, str) else f'{tipo} · {banco}', 'moeda': p['moeda'],
            'valor': 0.0, 'custo': 0.0, 'pnl': 0.0, 'ate': ''})
        for destino, origem in (('valor', 'valor_atual'), ('custo', 'custo_acumulado'), ('pnl', 'pnl_total')):
            g[destino] += _to_float(p.get(origem))
        g['ate'] = max(g['ate'], p.get('ultimo_mes') or '')
    valor, custo, pnl = ([(g['moeda'], g[c]) for g in grupos.values()] for c in ('valor', 'custo', 'pnl'))
    pct = ''
    if len(_por_moeda(custo)) == 1 and sum(v for _, v in custo):
        pct = f' ({sum(v for _, v in pnl) / sum(v for _, v in custo) * 100:.1f}%)'.replace('.', ',')
    texto = (f'{aviso}{onde}: {_valores_e_total(valor)}, em {plural(len(posicoes), "posição", "posições")}. '
             f'Investido: {_valores(custo)}. Resultado: {_valores(pnl)}{pct}.')
    return _lista(texto, [{
        'nome': g['nome'], 'valor': round(g['valor'], 2), 'moeda': g['moeda'],
        'detalhe': f'resultado {dinheiro(g["moeda"], g["pnl"])}' + (f' · até {mes_br(g["ate"])}' if g['ate'] else ' · sem valores mensais')}
        for g in sorted(grupos.values(), key=lambda g: -g['valor'])])


def _carteira_no_mes(posicoes, mes, onde, campo_tipo, historico, aviso):
    achadas = [(p, s) for p in posicoes for s in historico(p['id']) if s['mes_referencia'] == mes]
    if not achadas:
        ultimo = max((p.get('ultimo_mes') or '' for p in posicoes), default='')
        return {'resposta': f'{aviso}Não há valores registrados em {mes_br(mes)} para {onde}.'
                            + (f' O mês mais recente é {mes_br(ultimo)}.' if ultimo else '')}
    faltam = len(posicoes) - len(achadas)
    texto = (f'{aviso}{onde} em {mes_br(mes)}: {_valores((p["moeda"], s["valor_mercado"]) for p, s in achadas)}. '
             f'Resultado do mês: {_valores((p["moeda"], s["pnl_mensal"]) for p, s in achadas)}.')
    if faltam:
        texto += f' {plural(faltam, "posição não tem", "posições não têm")} valor nesse mês.'
    return _lista(texto, [{
        'nome': f'{p.get(campo_tipo) or "Sem tipo"} · {p.get("banco") or "Sem banco"}', 'moeda': p['moeda'],
        'valor': round(_to_float(s['valor_mercado']), 2),
        'detalhe': f'no mês, {dinheiro(p["moeda"], _to_float(s["pnl_mensal"]))}'} for p, s in achadas])


# ── Trader ───────────────────────────────────────────────────────────────────

def _dia(valor):
    s = str(valor or '')[:10]
    m = re.fullmatch(r'(\d\d)[/.](\d\d)[/.](\d{4})', s)
    return f'{m[3]}-{m[2]}-{m[1]}' if m else s.replace('.', '-')


def _quando(f):
    if f.get('mes'):
        return f' em {mes_br(f["mes"])}'
    if f.get('ano'):
        return f' em {f["ano"]}'
    if f.get('de') or f.get('ate'):
        return ' ' + re.sub('^de ', 'em ', _entre(f.get('de'), f.get('ate')))
    return ''


def _trader(user, op, ctx, hoje):
    f = op['filtro']
    todas = get_all_trader_positions(user)
    linhas = [t for t in todas if str(t.get('periodo') or '').startswith(f.get('mes') or f.get('ano') or '')
              and not _fora(_dia(t.get('close_time')), f.get('de'), f.get('ate'))]
    if not linhas:
        ultimo = max((str(t['periodo'] or '') for t in todas), default='')
        return {'resposta': f'Não há operações no Trader{_quando(f)}.'
                            + (f' O período mais recente é {mes_br(ultimo)}.' if len(ultimo) == 7 else '')}
    linhas, aviso = _escolher(linhas, op, 'Trader', 'symbol', 'conta_bancaria', 'type')
    moedas = db.moedas_das_contas(user)
    for t in linhas:
        t['moeda'] = moedas.get(t['conta_bancaria'])
    ganhas = sum(_to_float(t['gross_pl']) > 0 for t in linhas)
    custos = [(t['moeda'], sum(_to_float(t[c]) for c in ('commission', 'swap', 'rollover'))) for t in linhas]
    texto = (f'{aviso}Trader{_quando(f)}: resultado bruto de {_valores((t["moeda"], t["gross_pl"]) for t in linhas)} em '
             f'{plural(len(linhas), "operação", "operações")}, {_pct(ganhas, len(linhas))} com lucro.')
    if any(round(v, 2) for v in _por_moeda(custos).values()):
        texto += f' Comissões, swap e rollover, à parte: {_valores(custos)}.'
    sem = sorted({t['conta_bancaria'] or 'sem nome' for t in linhas if not t['moeda']})
    if sem:
        texto += f' Sem moeda no cadastro, por isso só mostro o número: {", ".join(sem)}.'
    campo = {'mes': 'periodo', 'conta': 'conta_bancaria', 'tipo': 'type', 'moeda': 'moeda'}.get(op.get('por'), 'symbol')
    grupos = {}
    for t in linhas:
        g = grupos.setdefault((t[campo] or 'Sem indicação', t['moeda']), {'valor': 0.0, 'n': 0, 'ganhas': 0})
        g['valor'] += _to_float(t['gross_pl'])
        g['n'] += 1
        g['ganhas'] += _to_float(t['gross_pl']) > 0
    ordem = sorted(grupos.items(), key=(lambda x: x[0][0]) if campo == 'periodo' else (lambda x: -abs(x[1]['valor'])))
    return _lista(texto, [{
        'nome': mes_br(nome) if campo == 'periodo' and len(nome) == 7 else nome, 'moeda': moeda or '',
        'valor': round(g['valor'], 2),
        'detalhe': f'{plural(g["n"], "operação", "operações")} · {_pct(g["ganhas"], g["n"])} com lucro'}
        for (nome, moeda), g in ordem])


# ── Impostos ─────────────────────────────────────────────────────────────────

def _impostos(user, op, ctx, hoje):
    f, pagos = op['filtro'], op.get('pagos')
    mes, aviso = _dias_em_mes(f, hoje)
    periodo = mes or f.get('ano') or ''
    campo = 'pagamento_mes_ano' if pagos else 'mes_ano'
    linhas = [t for t in get_all_lcto_impostos(user) if str(t.get(campo) or '').startswith(periodo)]
    quando = _quando({'mes': mes} if mes else {'ano': f.get('ano')})
    if pagos:
        quando = f' com pagamento{quando}' if quando else ''
    if not linhas:
        return {'resposta': f'{aviso}Não há impostos lançados{quando}.'}
    linhas, nada = _escolher(linhas, op, 'Impostos', 'tp_imposto')
    grupos = {}
    for t in linhas:
        t['moeda'] = t.get('moeda_pagamento') or 'EUR'
        t['liquido'] = _to_float(t['valor_imposto']) - _to_float(t['desconto_iva'])
        nome = mes_br(t[campo]) if op.get('por') == 'mes' and len(t[campo] or '') == 7 else t['tp_imposto'] or 'Sem tipo'
        g = grupos.setdefault((nome, t['moeda']), {'nome': nome, 'moeda': t['moeda'], 'valor': 0.0, 'n': 0})
        g['valor'] += t['liquido']
        g['n'] += 1
    texto = (f'{aviso}{nada}Impostos{quando}: {_valores((t["moeda"], t["liquido"]) for t in linhas)} líquidos, em '
             f'{plural(len(linhas))}.')
    if any(_to_float(t['desconto_iva']) for t in linhas):
        texto += (f' São {_valores((t["moeda"], t["valor_imposto"]) for t in linhas)} de imposto menos '
                  f'{_valores((t["moeda"], t["desconto_iva"]) for t in linhas)} de desconto de IVA.')
    return _lista(texto, [{'nome': g['nome'], 'valor': round(g['valor'], 2), 'moeda': g['moeda'], 'detalhe': plural(g['n'])}
                          for g in sorted(grupos.values(), key=lambda g: -g['valor'])])


def _aliquotas(user, op, ctx, hoje):
    linhas, aviso = _escolher(get_all_tipo_imposto(user), op, 'Tipos de Imposto', 'tp_imposto')
    if not linhas:
        return {'resposta': 'Não há tipos de imposto no cadastro.'}
    return {'resposta': aviso + ' '.join(
        f'{t["tp_imposto"]}: {_to_float(t["alq_imposto"]):g}%'.replace('.', ',')
        + (f', pagamento {t["pagamento"]}' if t.get('pagamento') else '') + '.' for t in linhas)}


# ── Empréstimos ──────────────────────────────────────────────────────────────

def _emprestimos(user, op, ctx, hoje):
    f = dict(op['filtro'])
    if f.get('de') == hoje.isoformat():
        f.pop('de'), f.pop('ate', None)  # "quanto me deve hoje" é o que está em aberto agora
    quando = _quando(f)
    todas = get_all_lcto_emprestimos(user)
    linhas = [t for t in todas if _dia(t.get('data_operacao') or t.get('data_emprestimo')).startswith(f.get('mes') or f.get('ano') or '')
              and not _fora(_dia(t.get('data_operacao') or t.get('data_emprestimo')), f.get('de'), f.get('ate'))]
    if not linhas:
        return {'resposta': f'Não há empréstimos lançados{quando}.'}
    linhas, aviso = _escolher(linhas, op, 'Empréstimos', 'beneficiario', 'obs')
    grupos = {}
    for t in linhas:
        moeda, nome = (t.get('moeda_emp') or 'BRL').upper(), t.get('beneficiario') or 'Sem beneficiário'
        g = grupos.setdefault((normalizar_texto(nome), moeda), {'nome': nome, 'moeda': moeda, 'emprestado': 0.0, 'pago': 0.0})
        campo = {'Empréstimo': 'emprestado', 'Pagamento': 'pago', 'Abatimento': 'pago'}.get(t['tipo'])
        if campo:
            g[campo] += _to_float(t['valor_operacao'])
    emprestado, pago = ([(g['moeda'], g[c]) for g in grupos.values()] for c in ('emprestado', 'pago'))
    texto = f'emprestado {_valores(emprestado)}, já pago {_valores(pago)}.'
    if quando:
        # Num período só se vê o movimento: o que está em aberto depende de tudo o que veio antes.
        return _lista(f'{aviso}Empréstimos{quando}: {texto}', [
            {'nome': g['nome'], 'valor': round(g['emprestado'], 2), 'moeda': g['moeda'],
             'detalhe': f'pago {dinheiro(g["moeda"], g["pago"])}'} for g in grupos.values()])
    aberto = _valores_e_total([(g['moeda'], g['emprestado'] - g['pago']) for g in grupos.values()])
    return _lista(f'{aviso}Empréstimos em aberto: {aberto}. Ao todo, {texto}', [
        {'nome': g['nome'], 'valor': round(g['emprestado'] - g['pago'], 2), 'moeda': g['moeda'],
         'detalhe': f'emprestado {dinheiro(g["moeda"], g["emprestado"])} · pago {dinheiro(g["moeda"], g["pago"])}'}
        for g in sorted(grupos.values(), key=lambda g: g['pago'] - g['emprestado'])])


# ── Saldo e patrimônio ───────────────────────────────────────────────────────

def _saldo(user, op, ctx, hoje):
    f = op['filtro']
    if f.get('ano') or op.get('por') == 'mes':
        ano = int(f.get('ano') or (f.get('mes') or hoje.isoformat())[:4])
        r = get_dashboard_cashflow(user, ano)
        total = r['summary']
        return _lista(_frase_saldo(str(ano), total['receitas'], total['despesas'], user), [
            {'nome': mes_br(m['mes']), 'valor': round(m['saldo_mes'], 2), 'moeda': 'EUR',
             'detalhe': f'receitas {dinheiro("EUR", m["receitas"])} · despesas {dinheiro("EUR", m["despesas"])}'}
            for m in r['rows'] if m['receitas'] or m['despesas']])
    mes, aviso = _dias_em_mes(f, hoje)
    mes = mes or hoje.isoformat()[:7]
    conn = get_connection()
    try:
        receitas, despesas = _monthly_revenues(conn, user, mes), _monthly_expenses(conn, user, mes)
    finally:
        conn.close()
    return {'resposta': aviso + _frase_saldo(mes, receitas, despesas, user)}


def _frase_saldo(periodo, receitas, despesas, user):
    nome = mes_br(periodo) if len(periodo) == 7 else periodo
    texto = (f'Saldo de {nome}: {dinheiro("EUR", receitas - despesas)}. Receitas {dinheiro("EUR", receitas)} '
             f'menos despesas {dinheiro("EUR", despesas)}, como na Visão Geral.')
    sem = db.sem_cotacao(user, periodo)
    return texto + (f' {plural(sem)} sem cotação {"ficou" if sem == 1 else "ficaram"} de fora.' if sem else '')


def _patrimonio(user, op, ctx, hoje):
    conn = get_connection()
    try:
        caixa = _cash_balance_until(conn, user, hoje.isoformat()[:7])
    finally:
        conn.close()
    aplicado = [((p.get('moeda') or 'BRL').upper(), p['valor_atual']) for p in investimentos_db.get_all_posicoes(user)]
    receber = [((t.get('moeda_emp') or 'BRL').upper(),
                _to_float(t['valor_operacao']) * {'Empréstimo': 1, 'Pagamento': -1, 'Abatimento': -1}.get(t['tipo'], 0))
               for t in get_all_lcto_emprestimos(user)]
    partes = [('Investimentos', aplicado, 'valor atual'), ('Caixa estimado', [('EUR', caixa)], 'receitas menos despesas até hoje'),
              ('A receber', receber, 'empréstimos em aberto')]
    totais = [_em_eur(pares) for _, pares, _ in partes]
    if None in totais:
        texto = 'Não consegui a cotação agora, por isso não somo tudo em EUR. ' + '. '.join(
            f'{nome}: {_valores(pares)}' for nome, pares, _ in partes) + '.'
        return {'resposta': texto}
    texto = f'Patrimônio estimado hoje: {dinheiro("EUR", sum(totais))}, com as mesmas parcelas da Visão Geral.'
    proprias = [(p['moeda'], p['valor_atual']) for p in reservas_db.get_all_posicoes(user) if p['origem'] == 'manual']
    if proprias:
        texto += f' As reservas próprias, {_valores(proprias)}, não entram nessa conta.'
    if op['filtro'].get('mes') or op['filtro'].get('ano'):
        texto += ' Só consulto o valor de hoje.'
    return _lista(texto, [{'nome': nome, 'valor': round(v, 2), 'moeda': 'EUR', 'detalhe': detalhe}
                          for (nome, _, detalhe), v in zip(partes, totais)])


# ── Cadastros ────────────────────────────────────────────────────────────────

def _contas(user, op, ctx, hoje):
    # Só o nome e a moeda. Número, senha e dados de acesso nunca são lidos aqui.
    contas = sorted(db.moedas_das_contas(user).items())
    if not contas:
        return {'resposta': 'Não há contas no cadastro.'}
    return {'resposta': f'{"É" if len(contas) == 1 else "São"} {plural(len(contas), "conta", "contas")}: '
                        + ', '.join(f'{nome} ({moeda})' if moeda else nome for nome, moeda in contas) + '.'}


def _categorias(user, op, ctx, hoje):
    partes = [f'{nome} ({len(ctx[campo])}): {", ".join(ctx[campo])}.'
              for campo, nome in (('despesas', 'Categorias de despesa'), ('receitas', 'Categorias de receita')) if ctx[campo]]
    return {'resposta': ' '.join(partes) or 'Não há categorias no cadastro.'}


def _cadastros(*args):
    return {'resposta': f'{_contas(*args)["resposta"]} {_categorias(*args)["resposta"]}'}


_RESPOSTAS = {
    'cadastros': _cadastros,
    'planejamento': _planejamento, 'investimentos': _investimentos, 'reservas': _reservas, 'trader': _trader,
    'impostos': _impostos, 'aliquotas': _aliquotas, 'emprestimos': _emprestimos, 'saldo': _saldo,
    'patrimonio': _patrimonio, 'contas': _contas, 'categorias': _categorias,
}
