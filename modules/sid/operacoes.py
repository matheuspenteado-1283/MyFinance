"""O que a SID sabe fazer aos lançamentos.

Um pedido do usuário vira uma operação: {acao, filtro, mudar}. Tanto faz se veio do chat, do Hermes
ou de um botão: passa sempre por `validar`, que só deixa seguir categorias e contas do próprio
usuário. Os lançamentos estão no formato do leitor de extratos.
"""
import datetime
import re
import time

from exchange_api import cotacao_ou_none
from modules.extratos.categorizer import NAO_CATEGORIZADO
from modules.extratos.categorizer import _normalizar as normalizar_texto
from modules.extratos.moeda import normalizar as normalizar_moeda

ACOES = {'consultar', 'lancar', 'alterar', 'excluir', 'confirmar_sugestoes', 'gravar', 'desfazer', 'conversa'}
MEDIDAS = ('lista', 'total', 'quantidade', 'maiores')
AGRUPAR = ('categoria', 'mes', 'conta', 'moeda')
# O resto do app, só para consulta. "lancamentos" são as despesas e receitas.
AREAS = ('planejamento', 'investimentos', 'reservas', 'trader', 'impostos', 'aliquotas', 'emprestimos', 'saldo',
         'patrimonio', 'contas', 'categorias', 'cadastros')
_MES = re.compile(r'^\d{4}-(0[1-9]|1[0-2])$')
# Abaixo dos 120 s do servidor. O que ficar sem cotação recalcula-se em Despesas Mensais.
_LIMITE_COTACOES = 60


class OperacaoInvalida(ValueError):
    """A mensagem é mostrada ao usuário."""


def _achar(nome, opcoes):
    alvo = normalizar_texto(nome)
    return next((o for o in opcoes if normalizar_texto(o) == alvo), None)


def _numero(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise OperacaoInvalida('Não percebi o valor indicado.')
    return float(v)


def validar(op, ctx):
    """Devolve a operação só com campos conhecidos e nomes iguais aos do cadastro do usuário."""
    if not isinstance(op, dict) or op.get('acao') not in ACOES:
        raise OperacaoInvalida('Não percebi o pedido.')
    acao = op['acao']
    if acao == 'conversa':
        return {'acao': acao, 'resposta': str(op.get('resposta') or '')[:1500]}
    if acao in ('gravar', 'desfazer'):
        return {'acao': acao}
    if acao == 'lancar':
        return {'acao': acao, 'lancamento': _validar_lancamento(op.get('lancamento'), ctx)}

    filtro = _validar_filtro(op.get('filtro') or {}, ctx)
    if acao == 'confirmar_sugestoes':
        return {'acao': acao, 'filtro': filtro or {'todos': True}}
    if acao == 'consultar' and op.get('area') not in (None, '', 'lancamentos'):
        if op['area'] not in AREAS:
            raise OperacaoInvalida('Não percebi que parte do MyFinance quer consultar.')
        return {'acao': acao, 'area': op['area'], 'filtro': filtro, 'pagos': op.get('pagos') is True,
                'por': op.get('por') if op.get('por') in (*AGRUPAR, 'tipo', 'ativo') else None}
    if acao == 'consultar':
        return {'acao': acao, 'filtro': filtro or {'todos': True},
                'medida': op.get('medida') if op.get('medida') in MEDIDAS else 'lista',
                'por': op.get('por') if op.get('por') in AGRUPAR else None}
    if not filtro:
        raise OperacaoInvalida('De quais lançamentos? Diga, por exemplo, “tudo que for Uber” ou “todos”.')
    if acao == 'excluir':
        return {'acao': acao, 'filtro': filtro}
    mudar = _validar_mudar(op.get('mudar') or {}, ctx)
    if not mudar:
        raise OperacaoInvalida('O que devo mudar: categoria, moeda, conta, período, divisão ou comentário?')
    return {'acao': acao, 'filtro': filtro, 'mudar': mudar}


def _validar_lancamento(n, ctx):
    if not isinstance(n, dict):
        raise OperacaoInvalida('Não percebi o lançamento.')
    r = {'descricao': ' '.join(str(n.get('descricao') or '').split())[:200], 'receita': n.get('receita') is True}
    if n.get('valor') is None:
        raise OperacaoInvalida('Qual é o valor? Escreva, por exemplo, “lança 25 euros de almoço”.')
    r['valor'] = round(_numero(n['valor']), 2)
    if not 0 < r['valor'] < 1e9:
        raise OperacaoInvalida('O valor tem de ser maior que zero.')
    if not r['descricao']:
        raise OperacaoInvalida('Qual é a descrição? Escreva, por exemplo, “lança 25 euros de almoço”.')
    for campo, ler in (('moeda', _moeda), ('data', _dia), ('mes', _periodo)):
        if n.get(campo):
            r[campo] = ler(n[campo])
    if n.get('categoria'):
        r['categoria'] = _categoria(n['categoria'], ctx)
    if n.get('conta'):
        r['conta'] = _conta(n['conta'], ctx)
    if isinstance(n.get('comentario'), str) and n['comentario'].strip():
        r['comentario'] = ' '.join(n['comentario'].split())[:500]
    return r


def _dia(valor):
    try:
        return datetime.datetime.strptime(str(valor), '%Y-%m-%d').date().isoformat()
    except ValueError:
        raise OperacaoInvalida('Não percebi a data. Escreva, por exemplo, 05/12/2026.') from None


def _categoria(nome, ctx):
    if normalizar_texto(nome) == normalizar_texto(NAO_CATEGORIZADO):
        return NAO_CATEGORIZADO
    achada = _achar(nome, ctx['despesas'] + ctx['receitas'])
    if not achada:
        raise OperacaoInvalida(f'Não encontrei a categoria “{nome}” na sua lista.')
    return achada


def _conta(nome, ctx):
    achada = _achar(nome, ctx['contas'])
    if not achada:
        raise OperacaoInvalida(f'Não encontrei a conta “{nome}” no seu cadastro.')
    return achada


def _moeda(valor):
    moeda = normalizar_moeda(valor)
    if not moeda:
        raise OperacaoInvalida(f'Não reconheço a moeda “{valor}”.')
    return moeda


def _periodo(valor):
    if not _MES.match(str(valor)):
        raise OperacaoInvalida('Não percebi o mês. Escreva, por exemplo, 11/2026.')
    return str(valor)


def _validar_filtro(f, ctx):
    if not isinstance(f, dict):
        raise OperacaoInvalida('Não percebi de quais lançamentos se trata.')
    r = {}
    texto = normalizar_texto(f.get('texto'))
    if texto:
        r['texto'] = texto[:200]
    if f.get('categoria'):
        # Uma categoria já apagada do cadastro continua a existir em lançamentos antigos.
        r['categoria'] = (_achar(f['categoria'], ctx['despesas'] + ctx['receitas'] + [NAO_CATEGORIZADO])
                          or str(f['categoria']))
    if f.get('conta'):
        r['conta'] = _achar(f['conta'], ctx['contas']) or str(f['conta'])
    if f.get('moeda'):
        r['moeda'] = _moeda(f['moeda'])
    if f.get('mes'):
        r['mes'] = _periodo(f['mes'])
    if f.get('ano'):
        if not re.fullmatch(r'20\d\d', str(f['ano'])):
            raise OperacaoInvalida('Não percebi o ano.')
        r['ano'] = str(f['ano'])
    for campo in ('de', 'ate', 'gravado_de', 'gravado_ate'):
        if f.get(campo):
            r[campo] = _dia(f[campo])
    if f.get('tipo') in ('receita', 'despesa'):
        r['tipo'] = f['tipo']
    for campo in ('valor_min', 'valor_max'):
        if f.get(campo) is not None:
            r[campo] = _numero(f[campo])
    for campo in ('sem_categoria', 'sem_moeda', 'entradas', 'todos'):
        if f.get(campo) is True:
            r[campo] = True
    return r


def _validar_mudar(m, ctx):
    if not isinstance(m, dict):
        raise OperacaoInvalida('Não percebi o que devo mudar.')
    r = {}
    if m.get('categoria'):
        r['categoria'] = _categoria(m['categoria'], ctx)
    if m.get('conta'):
        r['conta'] = _conta(m['conta'], ctx)
    if m.get('moeda'):
        r['moeda'] = _moeda(m['moeda'])
    if m.get('mes'):
        r['mes'] = _periodo(m['mes'])
    if isinstance(m.get('receita'), bool):
        r['receita'] = m['receita']
    if m.get('divisao') is not None:
        pct = _numero(m['divisao'])
        if not 0 <= pct <= 100:
            raise OperacaoInvalida('A divisão tem de somar 100%.')
        r['divisao'] = pct
    if isinstance(m.get('comentario'), str):
        texto = ' '.join(m['comentario'].split())[:500]
        # Vazio apaga os comentários: só vale se o pedido for apenas esse.
        if texto or not r:
            r['comentario'] = texto
    return r


# ── Escolha dos lançamentos ──────────────────────────────────────────────────

def _contem(texto, descricao):
    return re.search(rf'(?<!\w){re.escape(texto)}', descricao) is not None


def filtrar(linhas, filtro):
    escolhidas = [t for t in linhas if _passa(t, filtro)]
    texto = filtro.get('texto')
    if not texto:
        return escolhidas
    descricoes = [(t, normalizar_texto(t.get('busca') or t.get('descricao'))) for t in escolhidas]
    inteiras = [t for t, d in descricoes if _contem(texto, d)]
    if inteiras:
        return inteiras
    # "uber e bolt": só se separa quando a frase inteira não existe em nenhum lançamento.
    partes = [p.strip() for p in re.split(r',| e | ou ', texto) if len(p.strip()) >= 2]
    return [t for t, d in descricoes if len(partes) > 1 and any(_contem(p, d) for p in partes)]


def _passa(t, f):
    categoria = t.get('categoria') or NAO_CATEGORIZADO
    valor = abs(t.get('valor_original') or 0)
    return not (
        ('categoria' in f and normalizar_texto(categoria) != normalizar_texto(f['categoria']))
        or (f.get('sem_categoria') and categoria != NAO_CATEGORIZADO)
        or ('conta' in f and normalizar_texto(t.get('conta_bancaria')) != normalizar_texto(f['conta']))
        or ('moeda' in f and t.get('moeda') != f['moeda'])
        or (f.get('sem_moeda') and t.get('moeda'))
        or ('mes' in f and t.get('periodo') != f['mes'])
        or ('ano' in f and str(t.get('periodo') or '')[:4] != f['ano'])
        or _fora(t.get('data'), f.get('de'), f.get('ate'))
        or _fora(t.get('gravado'), f.get('gravado_de'), f.get('gravado_ate'))
        or ('tipo' in f and bool(t.get('receita')) != (f['tipo'] == 'receita'))
        or (f.get('entradas') and t.get('is_debit') is not False)
        or ('valor_min' in f and valor < f['valor_min'])
        or ('valor_max' in f and valor > f['valor_max'])
    )


def _fora(dia, de, ate):
    dia = str(dia or '')[:10]
    return bool(de and dia < de) or bool(ate and (not dia or dia > ate))


# ── Alteração ────────────────────────────────────────────────────────────────

def alterar(linhas, mudar, ctx, filtro=None):
    """Altera as linhas recebidas. O valor na moeda da despesa nunca muda."""
    if 'categoria' in mudar:
        for t in linhas:
            _por_categoria(t, mudar['categoria'], ctx)
            if filtro and set(filtro) == {'texto'}:
                t['regra'] = filtro['texto']
    if 'receita' in mudar:
        lista = ctx['receitas'] if mudar['receita'] else ctx['despesas']
        for t in linhas:
            if bool(t.get('receita')) != mudar['receita']:
                t['receita'] = mudar['receita']
                if t.get('categoria') not in lista:
                    t.update(categoria=NAO_CATEGORIZADO, sugestao=None, origem='nenhuma')
    for t in linhas:
        if 'conta' in mudar:
            t['conta_bancaria'] = mudar['conta']
        if 'mes' in mudar:
            t['periodo'] = mudar['mes']
        if 'comentario' in mudar:
            t['comentarios'] = mudar['comentario']
        if 'divisao' in mudar:
            valor = t.get('valor_original') or 0
            t['pag1'] = round(valor * mudar['divisao'] / 100, 2)
            t['pag2'] = round(valor - t['pag1'], 2)
    if 'moeda' in mudar:
        limite = time.monotonic() + _LIMITE_COTACOES
        for t in linhas:
            if t.get('moeda') == mudar['moeda'] and t.get('valor_eur') is not None:
                continue
            t['moeda'] = mudar['moeda']
            em_tempo = mudar['moeda'] == 'EUR' or time.monotonic() < limite
            t['cambio'] = cotacao_ou_none(t.get('data') or 'latest', t['moeda']) if em_tempo else None
            t['valor_eur'] = None if t['cambio'] is None else round((t.get('valor_original') or 0) * t['cambio'], 2)


def _por_categoria(t, categoria, ctx):
    t.update(categoria=categoria, sugestao=None, mudou=True, origem='escolha')
    if categoria == NAO_CATEGORIZADO:
        return
    em_despesas, em_receitas = categoria in ctx['despesas'], categoria in ctx['receitas']
    if em_despesas != em_receitas:
        t['receita'] = em_receitas


def confirmar_sugestoes(linhas, ctx):
    com_sugestao = [t for t in linhas if t.get('sugestao')
                    and (t.get('categoria') or NAO_CATEGORIZADO) == NAO_CATEGORIZADO
                    and t['sugestao'] in ctx['despesas'] + ctx['receitas']]
    for t in com_sugestao:
        _por_categoria(t, t['sugestao'], ctx)
    return com_sugestao


# ── Texto para o usuário ─────────────────────────────────────────────────────

def mes_br(ym):
    return f'{ym[5:]}/{ym[:4]}'


def dia_br(d):
    return f'{d[8:]}/{d[5:7]}/{d[:4]}'


def _entre(de, ate):
    if de and ate:
        return f'de {dia_br(de)}' if de == ate else f'entre {dia_br(de)} e {dia_br(ate)}'
    return f'desde {dia_br(de)}' if de else f'até {dia_br(ate)}'


def descrever_filtro(f):
    p = []
    if f.get('texto'):
        p.append(f'com “{f["texto"]}”')
    if f.get('categoria'):
        p.append(f'da categoria {f["categoria"]}')
    if f.get('sem_categoria'):
        p.append('sem categoria')
    if f.get('conta'):
        p.append(f'da conta {f["conta"]}')
    if f.get('moeda'):
        p.append(f'em {f["moeda"]}')
    if f.get('sem_moeda'):
        p.append('sem moeda')
    if f.get('mes'):
        p.append(f'de {mes_br(f["mes"])}')
    if f.get('ano'):
        p.append(f'de {f["ano"]}')
    if f.get('de') or f.get('ate'):
        p.append(f'com data {_entre(f.get("de"), f.get("ate"))}')
    if f.get('gravado_de') or f.get('gravado_ate'):
        p.append('com gravação ' + re.sub('^de ', 'em ', _entre(f.get('gravado_de'), f.get('gravado_ate'))))
    if f.get('tipo'):
        p.append(f'do tipo {f["tipo"]}')
    if f.get('entradas'):
        p.append('de entrada')
    if 'valor_min' in f:
        p.append(f'a partir de {f["valor_min"]:g}')
    if 'valor_max' in f:
        p.append(f'até {f["valor_max"]:g}')
    return ' '.join(p)


def descrever_mudanca(m, ctx):
    p = []
    if 'categoria' in m:
        p.append(f'categoria {m["categoria"]}')
    if 'moeda' in m:
        p.append(f'moeda {m["moeda"]}')
    if 'conta' in m:
        p.append(f'conta {m["conta"]}')
    if 'mes' in m:
        p.append(f'período {mes_br(m["mes"])}')
    if 'receita' in m:
        p.append('tipo receita' if m['receita'] else 'tipo despesa')
    if 'divisao' in m:
        a, b = ctx['pagadores']
        p.append(f'divisão {a} {m["divisao"]:g}% e {b} {100 - m["divisao"]:g}%')
    if 'comentario' in m:
        p.append(f'comentário “{m["comentario"]}”' if m['comentario'] else 'sem comentário')
    return ', '.join(p)


def plural(n, um='lançamento', varios='lançamentos'):
    return f'{n} {um if n == 1 else varios}'
