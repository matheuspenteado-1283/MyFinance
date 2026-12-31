"""O que o agente pode pedir ao MyFinance. Consultar responde logo; alterar só prepara uma proposta.

Nada aqui escreve no banco: a proposta fica à espera do sim do usuário (ver conversas.aplicar).
"""
import datetime
import re
import string
import time

from exchange_api import cotacao_ou_none
from modules.extratos.categorizer import NAO_CATEGORIZADO, Categorizador
from modules.extratos.categorizer import _normalizar as normalizar_texto

from . import areas_dados, operacoes, tabelas
from .consultas import dinheiro
from .operacoes import dia_br, mes_br, plural
from .tabelas import AREAS, EXTRATO, Campo, Invalido

MAX_LINHAS = 5000
_MAX_MOSTRAR = 200
_TEMPO_COTACOES = 30


class Sessao:
    """O que está ao alcance do agente num pedido: os dados do usuário, o extrato aberto e a planilha anexada."""

    def __init__(self, user, ctx, hoje, fuso=0, extrato=(), planilha=None):
        self.user, self._ctx, self.hoje, self.fuso = user, ctx, hoje, fuso
        self.extrato, self.planilha = list(extrato), planilha or []
        self._limite = None
        self.recomecar()

    def recomecar(self):
        self.ctx, self._linhas = dict(self._ctx), {}

    def area(self, nome):
        if nome == 'extrato':
            if not self.extrato:
                raise Invalido('Não há nenhum extrato aberto.')
            return EXTRATO
        if nome not in AREAS:
            raise Invalido(f'A área "{nome}" não existe. Áreas: {", ".join(AREAS)}, extrato, planilha.')
        return AREAS[nome]

    def linhas(self, nome):
        if nome not in self._linhas:
            self._linhas[nome] = tabelas.ler_extrato(self.extrato) if nome == 'extrato' else tabelas.ler(self.user, nome, self.fuso)
        return self._linhas[nome]

    def preparar(self, nome):
        if nome in ('investimentos_mensal', 'reservas_mensal'):
            posicoes = self.linhas(nome.replace('_mensal', ''))
            self.ctx['moeda_da_posicao'] = {t['id']: t['moeda'] for t in posicoes}
            self.ctx['nome_da_posicao'] = {t['id']: _rotulo(AREAS[nome.replace('_mensal', '')], t)[0] for t in posicoes}

    def cotar(self, data, moeda):
        if moeda == 'EUR':
            return 1.0
        self._limite = self._limite or time.monotonic() + _TEMPO_COTACOES
        return cotacao_ou_none(data, moeda) if moeda and time.monotonic() < self._limite else None


# ── Consultar ────────────────────────────────────────────────────────────────

def _campos_da_planilha(linhas):
    colunas = max((len(t) for t in linhas), default=0)
    return {'folha': Campo('Folha', 'inteiro'), 'linha': Campo('Linha', 'inteiro'), **{c: Campo(c) for c in _letras(colunas)}}


def _letras(n):
    a = string.ascii_uppercase
    return [a[i] if i < 26 else a[i // 26 - 1] + a[i % 26] for i in range(min(n, 200))]


def _da_planilha(s):
    if not s.planilha:
        raise Invalido('Não há nenhuma planilha anexada.')
    saida = []
    for f, folha in enumerate(s.planilha):
        saida += [{'folha': f, 'linha': i, **dict(zip(_letras(len(cels)), cels))} for i, cels in enumerate(folha)]
    return saida, _campos_da_planilha([c for folha in s.planilha for c in folha])


def _comparavel(v, tipo):
    if v is None or v == '':
        return None
    if tipo in ('numero', 'dinheiro', 'inteiro', 'posicao'):
        return tabelas._num(v)
    if tipo == 'data':
        return tabelas._data(str(v), 'dma', datetime.date.today().year)
    if tipo == 'mes':
        return tabelas._mes(str(v)) or str(v)
    if tipo == 'sim_nao':
        return v if isinstance(v, bool) else normalizar_texto(v) in ('sim', 's', 'true', '1')
    return normalizar_texto(v)


def _passa(t, filtro, campos):
    if not isinstance(filtro, dict):
        raise Invalido('Cada filtro é {"campo": ..., "op": ..., "valor": ...}.')
    campo, op, alvo = filtro.get('campo'), str(filtro.get('op') or 'igual'), filtro.get('valor')
    if campo != 'id' and campo not in campos:
        raise Invalido(f'O campo "{campo}" não existe aqui. Campos: id, {", ".join(campos)}.')
    if op not in _OPS:
        raise Invalido(f'O op "{op}" não existe. Use: {", ".join(_OPS)}.')
    tipo = campos[campo].tipo if campo != 'id' else 'texto'
    v = t.get(campo)
    if op in ('vazio', 'nao_vazio'):
        vazio = v in (None, '') or (tipo == 'categoria' and v == NAO_CATEGORIZADO)
        return vazio == (op == 'vazio')
    if op in ('contem', 'nao_contem'):
        partes = [normalizar_texto(a) for a in (alvo if isinstance(alvo, list) else [alvo])]
        return any(p in normalizar_texto(v) for p in partes) == (op == 'contem')
    alvos = [_comparavel(a, tipo) for a in (alvo if isinstance(alvo, list) else [alvo])]
    if None in alvos and alvo not in (None, ''):
        raise Invalido(f'O valor "{alvo}" não serve para comparar com "{campo}" ({tipo}).')
    v = _comparavel(v, tipo)
    if tipo in ('numero', 'dinheiro') and v is not None:
        v, alvos = round(v, 4), [None if a is None else round(a, 4) for a in alvos]
    if op == 'entre':
        if len(alvos) != 2 or None in alvos:
            raise Invalido('"entre" precisa de uma lista com dois valores.')
        return v is not None and alvos[0] <= v <= alvos[1]
    if op in ('igual', 'em', 'diferente'):
        return (v in alvos) == (op != 'diferente')
    if len(alvos) != 1 or alvos[0] is None:
        raise Invalido(f'"{op}" precisa de um valor.')
    return v is not None and {'maior': v > alvos[0], 'menor': v < alvos[0], 'maior_igual': v >= alvos[0],
                              'menor_igual': v <= alvos[0]}[op]


_OPS = ('igual', 'diferente', 'contem', 'nao_contem', 'maior', 'menor', 'maior_igual', 'menor_igual', 'entre', 'em',
        'vazio', 'nao_vazio')


def _escolher(linhas, campos, filtros):
    filtros = filtros or []
    if not isinstance(filtros, list):
        filtros = [filtros]
    # Com zero linhas, os filtros errados também têm de ser ditos.
    for f in filtros:
        _passa({}, f, campos)
    return [t for t in linhas if all(_passa(t, f, campos) for f in filtros)]


def _curto(v):
    return v[:160] if isinstance(v, str) else round(v, 4) if isinstance(v, float) else v


def _lista(v):
    return v if isinstance(v, list) else [] if v in (None, '') else [v]


def consultar(s, args):
    nome = args.get('area')
    if nome == 'planilha':
        linhas, campos = _da_planilha(s)
        moeda = None
    else:
        a = s.area(nome)
        linhas, campos, moeda = s.linhas(nome), a.campos, a.moeda
    achadas = _escolher(linhas, campos, args.get('filtros'))
    r = {'total': len(achadas)}
    grupos, medidas = _lista(args.get('agrupar')), _lista(args.get('medidas'))
    if grupos or medidas:
        return {**r, **_agrupar(achadas, campos, moeda, grupos, medidas)}
    ordem = str(args.get('ordenar') or '')
    if ordem:
        campo = ordem.lstrip('-')
        if campo != 'id' and campo not in campos:
            raise Invalido(f'Não dá para ordenar por "{campo}". Campos: {", ".join(campos)}.')
        achadas.sort(key=lambda t: (t.get(campo) is not None, t.get(campo) if isinstance(t.get(campo), (int, float)) else 0,
                                    str(t.get(campo) or '')), reverse=ordem.startswith('-'))
    mostrar = _lista(args.get('campos')) or list(campos)
    if errados := [c for c in mostrar if c != 'id' and c not in campos]:
        raise Invalido(f'Estes campos não existem aqui: {", ".join(map(str, errados))}. Campos: {", ".join(campos)}.')
    limite = args.get('limite') if type(args.get('limite')) is int else 40
    limite = max(1, min(limite, _MAX_MOSTRAR))
    salto = max(args.get('saltar') if type(args.get('saltar')) is int else 0, 0)
    pagina = achadas[salto:salto + limite]
    chave = [] if nome == 'planilha' else ['id']
    r['linhas'] = [{c: _curto(t.get(c)) for c in dict.fromkeys(chave + mostrar) if t.get(c) not in (None, '')} for t in pagina]
    if len(achadas) > salto + len(pagina):
        r['aviso'] = f'Mostradas {len(pagina)} de {len(achadas)}. Use "saltar", ou "agrupar" e "medidas" para somar tudo.'
    return r


def _agrupar(linhas, campos, moeda, grupos, medidas):
    contas = []
    for m in medidas or ['contar']:
        func, _, campo = str(m).partition(':')
        if func not in ('contar', 'soma', 'media', 'maior', 'menor') or (func != 'contar' and campo not in campos):
            raise Invalido(f'A medida "{m}" não existe. Use "contar", "soma:campo", "media:campo", "maior:campo" ou "menor:campo".')
        contas.append((str(m), func, campo))
    cortes = []
    for g in map(str, grupos):
        campo, _, parte = g.partition(':')
        if campo not in campos or parte not in ('', 'mes', 'ano'):
            raise Invalido(f'Não dá para agrupar por "{g}". Campos: {", ".join(campos)}. Nas datas pode usar "campo:mes" ou "campo:ano".')
        cortes.append((g, campo, {'': None, 'mes': 7, 'ano': 4}[parte]))
    # Moedas diferentes nunca se somam.
    if moeda and all(c != moeda for _, c, _ in cortes) and any(
            f != 'contar' and campos[c].tipo == 'dinheiro' and not c.endswith(('_eur', '_brl')) for _, f, c in contas):
        cortes.append((moeda, moeda, None))
    juntos = {}
    for t in linhas:
        chave = tuple(str(t.get(c) or '')[:n] if n else t.get(c) for _, c, n in cortes)
        juntos.setdefault(chave, []).append(t)
    saida = []
    for chave, itens in juntos.items():
        g = {nome: v for (nome, _, _), v in zip(cortes, chave)}
        for nome, func, campo in contas:
            valores = [tabelas._num(t.get(campo)) for t in itens if t.get(campo) not in (None, '')] if campo else []
            g[nome] = len(itens) if func == 'contar' else round(
                {'soma': sum, 'maior': max, 'menor': min, 'media': lambda v: sum(v) / len(v)}[func](valores), 2) if valores else 0
            if campo and len(valores) < len(itens):
                g['sem_valor'] = len(itens) - len(valores)
        saida.append(g)
    # Tempo por ordem; o resto, do maior para o menor.
    if cortes and (cortes[0][2] or campos[cortes[0][1]].tipo in ('mes', 'data')):
        saida.sort(key=lambda g: str(g[cortes[0][0]]))
    else:
        saida.sort(key=lambda g: -g[contas[0][0]])
    return {'grupos': saida[:_MAX_MOSTRAR], **({'aviso': f'Mostrados {_MAX_MOSTRAR} de {len(saida)} grupos.'} if len(saida) > _MAX_MOSTRAR else {})}


def resumo(s, args):
    """As contas que as telas fazem: orçamento gasto, rentabilidade, saldo, património..."""
    filtro = {k: v for k, v in (('mes', args.get('mes')), ('ano', args.get('ano')), ('texto', args.get('nome')),
                                ('tipo', args.get('tipo'))) if v}
    try:
        op = operacoes.validar({'acao': 'consultar', 'area': args.get('tela'), 'filtro': filtro, 'por': args.get('por'),
                                'pagos': args.get('pagos')}, s.ctx)
    except operacoes.OperacaoInvalida as e:
        raise Invalido(str(e)) from None
    if not op.get('area'):
        raise Invalido('Telas com resumo: ' + ', '.join(_TELAS) + '. Para despesas, use consultar.')
    r = areas_dados.responder(s.user, op, s.ctx, s.hoje)
    return {'texto': r['resposta'], **({'grupos': r['consulta'].get('grupos')} if r.get('consulta') else {})}


_TELAS = ('planejamento', 'investimentos', 'reservas', 'trader', 'impostos', 'emprestimos', 'saldo', 'patrimonio')


# ── Propor alterações ────────────────────────────────────────────────────────

def _novo_valor(area, campo, pedido, linha, ctx, **como):
    """O valor pedido, ou uma conta sobre o que lá está: acrescentar, trocar, multiplicar, somar, copiar."""
    if not isinstance(pedido, dict):
        return tabelas.converter(area, campo, pedido, ctx, **como)
    atual = linha.get(campo)
    if len(pedido) != 1:
        raise Invalido(f'Em "{campo}" indique só uma operação.')
    conta, valor = next(iter(pedido.items()))
    if conta == 'acrescentar':
        texto = str(atual or '')
        # Pedir duas vezes o mesmo não o repete.
        valor = texto if normalizar_texto(valor) in normalizar_texto(texto) else f'{texto} {valor}'.strip()
    elif conta == 'trocar' and isinstance(valor, list) and len(valor) == 2 and str(valor[0]):
        valor = re.sub(re.escape(str(valor[0])), lambda _: str(valor[1]), str(atual or ''), flags=re.I)
    elif conta in ('multiplicar', 'somar') and isinstance(valor, (int, float)) and not isinstance(valor, bool):
        valor = round(tabelas._num(atual) * valor if conta == 'multiplicar' else tabelas._num(atual) + valor, 4)
        if area.campos.get(campo) and area.campos[campo].tipo == 'dinheiro':
            valor = round(valor, 2)
    elif conta == 'copiar' and valor in area.campos:
        valor = linha.get(valor)
    else:
        raise Invalido(f'Operação desconhecida em "{campo}": use acrescentar, trocar, multiplicar, somar ou copiar.')
    return tabelas.converter(area, campo, valor, ctx, **como)


class Proposta:
    def __init__(self, s, marca):
        self.s, self.marca = s, marca
        self.passos, self.avisos, self.regras = [], [], {}

    def _passo(self, nome, tipo, linhas, **extra):
        if linhas:
            self.passos.append({'area': nome, 'tipo': tipo, 'linhas': linhas, **extra})
        if sum(len(p['linhas']) for p in self.passos) > MAX_LINHAS:
            raise Invalido(f'São mais de {MAX_LINHAS} linhas. Faça por partes.')

    def alterar(self, nome, pares, **como):
        """pares: [(linha, {campo: pedido})]."""
        s, a = self.s, self.s.area(nome)
        s.preparar(nome)
        mudadas = []
        for t, valores in pares:
            novo = {k: v for k, v in t.items() if k not in ('_banco', '_mexida')}
            mudou = set()
            for campo, pedido in valores.items():
                v = _novo_valor(a, campo, pedido, t, s.ctx, **como)
                if (None if v == '' else v) != (None if t.get(campo) == '' else t.get(campo)):
                    novo[campo] = v
                    mudou.add(campo)
            if not mudou:
                continue
            if a.calcular:
                a.calcular(novo, mudou, t, s.ctx, s.cotar)
            colunas = [c for c in novo if c not in ('id', 'posicao', 'gravado_em') and novo[c] != t.get(c)]
            mudadas.append({'id': t['id'], 'antes': {c: t['_banco'].get(c) for c in colunas},
                            'depois': {c: tabelas.para_banco(a, c, novo[c]) for c in colunas},
                            'rotulo': _rotulo(a, t), 'mudancas': _mudancas(a, t, novo, mudou)})
            if nome == 'despesas' and 'categoria_final' in mudou:
                self._aprender(novo['descricao'], novo['categoria_final'])
            t.update(novo)
            t['_banco'] = {**t['_banco'], **mudadas[-1]['depois']}
            t['_mexida'] = t.get('_mexida') or bool(mudou & set(a.unicos))
        self._unicos(nome, a)
        self._passo(nome, 'alterar', mudadas)
        apagados = {}
        for m in mudadas:
            for x in m['mudancas']:
                if x['tipo'] == 'texto' and x['antes'] and normalizar_texto(x['antes']) not in normalizar_texto(x['depois']):
                    apagados[x['campo']] = apagados.get(x['campo'], 0) + 1
        for campo, n in apagados.items():
            self.avisos.append(f'Em {plural(n, "linha", "linhas")}, o que está agora em {campo} é substituído.')
        return len(mudadas)

    def _unicos(self, nome, a):
        if not a.unicos:
            return
        vistos = {}
        for t in self.s.linhas(nome):
            chave = tuple(normalizar_texto(t.get(c)) for c in a.unicos)
            if chave in vistos and any(x.get('_novo') or x.get('_mexida') for x in (t, vistos[chave])):
                raise Invalido(f'Já existe em {a.titulo} uma linha igual em {", ".join(a.unicos)} (id {vistos[chave]["id"]}): '
                               'altere essa em vez de criar outra.')
            vistos.setdefault(chave, t)

    def _aprender(self, descricao, categoria):
        padrao = str(descricao or '').lower().strip()
        if len(padrao) < 3 or categoria == NAO_CATEGORIZADO:
            return
        if self.regras.setdefault(padrao, categoria) != categoria:
            self.regras[padrao] = None   # a mesma descrição com duas categorias não ensina nada

    def inserir(self, nome, linhas, repetidos=False, **como):
        s, a = self.s, self.s.area(nome)
        if nome == 'extrato':
            raise Invalido('Não se inserem linhas no extrato aberto. Para lançar uma despesa, use a área "despesas".')
        s.preparar(nome)
        novas, iguais = [], 0
        gravadas = {_impressao(t) for t in s.linhas(nome)} if nome == 'despesas' else set()
        for valores in linhas:
            if not isinstance(valores, dict) or not valores:
                raise Invalido('Cada linha a inserir é um objeto {campo: valor}.')
            novo = {c: tabelas.converter(a, c, v, s.ctx, **como) for c, v in valores.items() if c != 'id'}
            if nome in ('despesas', 'receitas') and not novo.get('data'):
                novo['data'] = s.hoje.isoformat()
            if falta := [c for c in a.obrigatorios if novo.get(c) in (None, '')]:
                raise Invalido(f'Faltam campos obrigatórios em {a.titulo}: {", ".join(falta)}. Se o usuário não os disse, pergunte-lhe.')
            sugestao = None
            if nome == 'despesas':
                if _impressao(novo) in gravadas and not repetidos:
                    iguais += 1
                    continue
                if not novo.get('categoria_final'):
                    achada = self._categorizar(novo)
                    novo['categoria_final'], sugestao = achada['categoria'], achada['sugestao']
                else:
                    self._aprender(novo['descricao'], novo['categoria_final'])
            if nome in ('despesas', 'receitas'):
                novo['comentarios'] = self.marca(novo.get('comentarios'))
            # O usuário vê o que pediu e o que decide por ele: categoria, período e comentário.
            mostrar = {*valores, 'categoria_final', 'mes_referencia', 'comentarios'}
            mudou = set(novo)
            if a.calcular:
                a.calcular(novo, mudou, {}, s.ctx, s.cotar)
            visto = novo if 'posicao_id' not in novo else {
                **novo, 'posicao': s.ctx['nome_da_posicao'][novo['posicao_id']], 'moeda': s.ctx['moeda_da_posicao'][novo['posicao_id']]}
            linha = {'depois': {c: tabelas.para_banco(a, c, v) for c, v in novo.items()}, 'rotulo': _rotulo(a, visto),
                     'mudancas': _mudancas(a, {}, visto, [c for c in a.campos if c in mostrar and c not in (*a.rotulo, a.moeda)])}
            if sugestao:
                linha['sugestao'] = sugestao
            novas.append(linha)
            s.linhas(nome).append({'id': 'novo', **novo, '_novo': True, '_banco': {}})
            self._citavel(nome, novo)
        self._unicos(nome, a)
        if iguais:
            self.avisos.append(f'{plural(iguais, "linha já existe igual e fica", "linhas já existem iguais e ficam")} de fora.')
        self._passo(nome, 'inserir', novas)
        if sugeridas := sorted({t['sugestao'] for t in novas if t.get('sugestao')}):
            self.avisos.append(f'Sem categoria certa: fica “{NAO_CATEGORIZADO}”. Pelo histórico, sugiro {", ".join(sugeridas)}.')
        if nome != 'despesas' and a.moeda and any(t['depois'].get('valor_eur', 0) is None for t in novas):
            self.avisos.append('Não consegui a cotação agora: o valor em EUR fica por preencher.')
        return len(novas)

    def _categorizar(self, novo):
        self._cat = getattr(self, '_cat', None) or Categorizador.do_usuario(self.s.user)
        return self._cat.classificar(novo['descricao'], bool(novo.get('receita')))

    def _citavel(self, nome, novo):
        """Uma categoria ou conta criada nesta proposta já pode ser usada nas linhas seguintes."""
        onde = {'categorias_despesa': ('despesas', 'despesa'), 'categorias_receita': ('receitas', 'descricao'),
                'contas': ('contas', 'descricao')}.get(nome)
        if onde:
            self.s.ctx[onde[0]] = [*self.s.ctx[onde[0]], novo[onde[1]]]

    def apagar(self, nome, linhas):
        a = self.s.area(nome)
        if nome == 'contas':
            raise Invalido('Contas não se apagam por aqui, porque guardam os dados de acesso. Diga ao usuário que o faz em Cadastros, Contas.')
        if a.filhos:
            ids = {t['id'] for t in linhas}
            filhas = [t for t in self.s.linhas(a.filhos) if t['posicao_id'] in ids]
            if filhas:
                self.apagar(a.filhos, filhas)
                self.avisos.append('A evolução mensal destas posições também é apagada.')
        self._passo(nome, 'apagar', [{'id': t['id'], 'antes': {c: v for c, v in t['_banco'].items() if c in a.campos and not (a.origem and c in ('posicao', 'moeda'))},
                                      'rotulo': _rotulo(a, t), 'mudancas': []} for t in linhas])
        fora = {id(t) for t in linhas}
        self.s._linhas[nome] = [t for t in self.s.linhas(nome) if id(t) not in fora]
        return len(linhas)

    def pronta(self):
        if not self.passos:
            return None
        areas = {p['area'] for p in self.passos}
        if 'extrato' in areas and len(areas) > 1:
            raise Invalido('O extrato aberto altera-se numa proposta só dele.')
        return {'passos': self.passos, 'avisos': self.avisos, 'regras': {p: c for p, c in self.regras.items() if c}}


def _impressao(t):
    return (str(t.get('data') or '')[:10], normalizar_texto(t.get('descricao')), round(tabelas._num(t.get('valor_original')), 2),
            t.get('moeda'), normalizar_texto(t.get('conta_bancaria')))


def _por_id(s, nome, ids):
    linhas = {str(t['id']): t for t in s.linhas(nome) if not t.get('_novo')}
    if faltam := [i for i in map(str, ids) if i not in linhas]:
        raise Invalido(f'Estes ids não existem em {nome}: {", ".join(faltam[:10])}. Consulte primeiro.')
    return [linhas[i] for i in dict.fromkeys(map(str, ids))]


def _alvo(s, nome, op):
    if op.get('ids'):
        return _por_id(s, nome, _lista(op['ids']))
    if not op.get('filtros') and op.get('todas') is not True:
        raise Invalido('Indique "ids", "filtros" ou "todas": true, para dizer que linhas são.')
    a = s.area(nome)
    achadas = [t for t in _escolher(s.linhas(nome), a.campos, op.get('filtros')) if not t.get('_novo')]
    if not achadas:
        raise Invalido(f'Nenhuma linha de {a.titulo} passa nesses filtros. Consulte para ver o que existe.')
    return achadas


def propor(s, args, marca):
    p = Proposta(s, marca)
    ops = _lista(args.get('operacoes'))
    if not ops:
        raise Invalido('Falta "operacoes".')
    for op in ops[:20]:
        if not isinstance(op, dict):
            raise Invalido('Cada operação é um objeto.')
        nome, tipo = op.get('area'), op.get('tipo')
        s.area(nome)
        if tipo == 'inserir':
            p.inserir(nome, _lista(op.get('linhas') or op.get('valores')), op.get('repetidos') is True)
        elif tipo == 'apagar':
            p.apagar(nome, _alvo(s, nome, op))
        elif tipo == 'alterar':
            if op.get('linhas'):
                linhas = [x for x in _lista(op['linhas']) if isinstance(x, dict) and 'id' in x]
                alvos = _por_id(s, nome, [x['id'] for x in linhas])
                valores = {str(x['id']): {k: v for k, v in x.items() if k != 'id'} for x in linhas}
                p.alterar(nome, [(t, valores[str(t['id'])]) for t in alvos])
            elif isinstance(op.get('valores'), dict) and op['valores']:
                p.alterar(nome, [(t, op['valores']) for t in _alvo(s, nome, op)])
            else:
                raise Invalido('Falta "valores": {campo: valor}, ou "linhas": [{"id": ..., campo: valor}].')
        else:
            raise Invalido('O "tipo" é inserir, alterar ou apagar.')
    return p


def cruzar_planilha(s, args, marca):
    """Compara a planilha com uma área, linha a linha, e propõe as diferenças."""
    nome = args.get('area')
    a = s.area(nome)
    linhas, colunas = _da_planilha(s)
    folha = args.get('folha') if type(args.get('folha')) is int else 0
    primeira = args.get('primeira') if type(args.get('primeira')) is int else 1
    ultima = args.get('ultima') if type(args.get('ultima')) is int else 10**9
    linhas = [t for t in linhas if t['folha'] == folha and primeira <= t['linha'] <= ultima
              and any(v not in (None, '') for c, v in t.items() if c not in ('folha', 'linha'))]
    chave, mudar, fixos = args.get('chave') or {}, args.get('campos') or {}, args.get('fixos') or {}
    for d in (chave, mudar, fixos):
        if not isinstance(d, dict):
            raise Invalido('"chave" e "campos" são {campo: coluna da planilha}; "fixos" é {campo: valor}.')
    for campo, coluna in [*chave.items(), *mudar.items()]:
        if coluna not in colunas:
            raise Invalido(f'A coluna "{coluna}" não existe na planilha. Colunas: {", ".join(list(colunas)[2:])}.')
        if campo != 'id' and campo not in a.campos:
            raise Invalido(f'O campo "{campo}" não existe em {a.titulo}. Campos: {", ".join(a.campos)}.')
    if not chave and args.get('inserir_novas') is not True:
        raise Invalido('Falta "chave": os campos que identificam a mesma linha nos dois lados.')
    como = {'decimal': args.get('decimal') if args.get('decimal') in (',', '.') else ',',
            'ordem': args.get('ordem_data') if args.get('ordem_data') in ('dma', 'mda', 'amd') else 'dma', 'ano': s.hoje.year}
    s.preparar(nome)

    def ler(campo, coluna, t):
        if campo == 'id':
            return re.sub(r'\.0$', '', str(t.get(coluna) or ''))
        d = a.campos[campo]
        if not d.editavel:
            d_livre = tabelas.Area(a.titulo, a.tabela, {campo: d._replace(editavel=True)}, ())
            return tabelas.converter(d_livre, campo, t.get(coluna), s.ctx, **como)
        return tabelas.converter(a, campo, t.get(coluna), s.ctx, **como)

    def para_procurar(campo, coluna, t):
        try:
            return ler(campo, coluna, t)
        except Invalido:
            # Um nome fora do cadastro lê-se bem: só não existe do lado do app.
            if campo != 'id' and a.campos[campo].tipo in ('categoria', 'conta', 'opcao') and t.get(coluna) not in (None, ''):
                return t[coluna]
            raise

    def igual(v):
        return round(abs(v), 2) if isinstance(v, (int, float)) and not isinstance(v, bool) else normalizar_texto(v)

    existentes = {}
    for t in s.linhas(nome):
        existentes.setdefault(tuple(igual(t.get(c)) for c in chave), []).append(t)
    pares, novas, falta, dupla, mas = [], [], [], [], []
    for t in linhas:
        try:
            k = tuple(igual(para_procurar(c, col, t)) for c, col in chave.items())
            valores = {c: ler(c, col, t) for c, col in mudar.items() if t.get(col) not in (None, '')}
            achadas = existentes.get(k, []) if chave else []
            if len(achadas) == 1:
                pares.append((achadas[0], {**valores, **fixos}))
            elif achadas:
                dupla.append(t['linha'])
            elif args.get('inserir_novas') is True:
                novas.append({**{c: ler(c, col, t) for c, col in chave.items() if c != 'id'}, **valores, **fixos})
            else:
                falta.append(t['linha'])
        except Invalido as e:
            mas.append((t['linha'], str(e)))
    if linhas and len(mas) > len(linhas) / 2:
        raise Invalido(f'{len(mas)} de {len(linhas)} linhas não se leram. Exemplo, linha {mas[0][0]}: {mas[0][1]} '
                       'Confirme "primeira", as colunas, "decimal" e "ordem_data".')
    vezes = {}
    for t, _ in pares:
        vezes[id(t)] = vezes.get(id(t), 0) + 1
    p = Proposta(s, marca)
    mudadas = p.alterar(nome, [(t, v) for t, v in pares if vezes[id(t)] == 1]) if pares else 0
    if novas:
        p.inserir(nome, novas)
    iguais = len(pares) - mudadas

    def dizer(ns, um, varios):
        if ns:
            p.avisos.append(f'{plural(len(ns), um, varios)} ({"linha" if len(ns) == 1 else "linhas"} '
                            f'{", ".join(str(n + 1) for n in ns[:8])}{"..." if len(ns) > 8 else ""}).')
    if repetidas := sum(n for n in vezes.values() if n > 1):
        p.avisos.append(f'{repetidas} linhas da planilha apontam para o mesmo registro e ficam de fora.')
        iguais -= repetidas
    if iguais > 0:
        p.avisos.append(f'{plural(iguais, "linha já está igual", "linhas já estão iguais")}.')
    dizer(falta, 'linha da planilha não existe no MyFinance', 'linhas da planilha não existem no MyFinance')
    dizer(dupla, 'linha da planilha corresponde a mais de um registro e fica de fora',
          'linhas da planilha correspondem a mais de um registro e ficam de fora')
    dizer([n for n, _ in mas], 'linha da planilha não se leu', 'linhas da planilha não se leram')
    return p


# ── Mostrar ao usuário ───────────────────────────────────────────────────────

def _texto(v, d, linha, area):
    if v in (None, ''):
        return ''
    if d.tipo == 'dinheiro':
        moeda = linha.get(area.moeda) if area.moeda else None
        return dinheiro(moeda, tabelas._num(v)).replace('sem moeda ', '')
    if d.tipo == 'sim_nao':
        return 'Sim' if v else 'Não'
    if d.tipo == 'data' and re.fullmatch(r'\d{4}-\d\d-\d\d', str(v)):
        return dia_br(v)
    if d.tipo == 'mes' and re.fullmatch(r'\d{4}-\d\d', str(v)):
        return mes_br(v)
    if d.tipo == 'numero':
        return f'{tabelas._num(v):g}'.replace('.', ',')
    return str(v)


def _rotulo(a, t):
    partes = [_texto(t.get(c), a.campos[c], t, a) for c in a.rotulo]
    return [partes[0] or '(sem nome)', ' · '.join(p for p in partes[1:] if p)]


def _mudancas(a, antes, novo, campos):
    return [{'campo': a.campos[c].rotulo, 'tipo': 'texto' if a.campos[c].tipo == 'texto' else 'outro',
             'antes': _texto(antes.get(c), a.campos[c], antes, a), 'depois': _texto(novo.get(c), a.campos[c], novo, a)}
            for c in a.campos if c in campos]


_VERBOS = {'inserir': 'Inserir', 'alterar': 'Alterar', 'apagar': 'Apagar'}


def apresentar(proposta):
    """O que o usuário vê antes de confirmar. Sai dos dados que vão ser gravados, e não do texto do agente."""
    passos = []
    for p in proposta['passos']:
        area = EXTRATO if p['area'] == 'extrato' else AREAS[p['area']]
        n, comuns = len(p['linhas']), []
        if p['tipo'] == 'alterar':
            campos = {}
            for t in p['linhas']:
                for m in t['mudancas']:
                    campos.setdefault(m['campo'], []).append(m['depois'])
            for campo, vs in campos.items():
                comuns.append(f'{campo}: “{vs[0]}”' if len(set(vs)) == 1 and vs[0] else
                              f'{campo}: vazio' if set(vs) == {''} else f'{campo}: {len(set(vs))} valores')
        # Numa só linha, o antes e o depois já dizem tudo.
        passos.append({'titulo': f'{_VERBOS[p["tipo"]]} {plural(n, "linha", "linhas")} em {area.titulo}', 'mudancas': comuns if n > 1 else [], 'total': n,
                       'exemplos': [{'nome': t['rotulo'][0], 'detalhe': t['rotulo'][1],
                                     'mudancas': [m for m in t['mudancas'] if m['depois'] or m['antes']][:8]} for t in p['linhas'][:5]]})
    tipos = {p['tipo'] for p in proposta['passos']}
    total = sum(p['total'] for p in passos)
    botao = f'{_VERBOS[tipos.pop()]} {total}' if len(tipos) == 1 else f'Confirmar {total} mudanças'
    ensina = ['Também passo a categorizar assim os próximos lançamentos iguais.'] if proposta['regras'] else []
    return {'passos': passos, 'avisos': proposta['avisos'] + ensina, 'botao': botao}


def para_o_agente(proposta):
    v = apresentar(proposta)
    return {'preparado': [{'o_que': p['titulo'], 'mudancas': p['mudancas'], 'exemplos': p['exemplos'][:3]} for p in v['passos']],
            'avisos': v['avisos']}
