import datetime
import re

from flask import jsonify, request, session

from modules.auth import login_required
from modules.despesas_mensais.db import get_despesas_mensais, save_despesas_mensais_batch
from modules.extratos.categorizer import NAO_CATEGORIZADO, _normalizar
from modules.extratos.moeda import normalizar as normalizar_moeda

from modules.receitas_mensais.db import get_receitas_mensais

from . import areas_dados, bp, consultas, db, hermes, lancar
from .comandos import interpretar
from .operacoes import (
    OperacaoInvalida, alterar, confirmar_sugestoes, descrever_filtro, descrever_mudanca, dia_br, filtrar, mes_br,
    plural, validar,
)

_MAX_LANCAMENTOS = 5000
AJUDA = ('Não percebi bem o pedido. Pode perguntar, por exemplo, “quanto gastei em Mercado este mês?” ou '
         '“quanto tenho investido?”, '
         'corrigir com “tudo que for Uber é Transporte”, “a moeda é BRL”, “coloca tudo na conta Itaú” ou '
         '“coloca Viagem a Roma nos comentários”, ou lançar com “25 euros de almoço hoje”.')


@bp.errorhandler(OperacaoInvalida)
def _operacao_invalida(erro):
    return jsonify({'resposta': str(erro)})


def _so_confirmado(corpo):
    """Regra do app: a SID só altera dados depois de o usuário responder que sim à pergunta dela."""
    if corpo.get('confirmado') is not True:
        raise OperacaoInvalida('Preciso da sua confirmação antes de alterar. Não mudei nada.')


def _fuso(corpo):
    fuso = corpo.get('fuso')
    return fuso if type(fuso) is int and abs(fuso) <= 14 * 60 else 0


def _hoje(corpo):
    """O dia no relógio do usuário, que pode não ser o do servidor."""
    try:
        return datetime.date.fromisoformat(str(corpo.get('hoje')))
    except ValueError:
        return datetime.date.today()


def _marcar(comentarios, hoje):
    """Deixa registado que foi a SID a lançar, e em que dia: SID-DDMMAA."""
    marca, texto = f'SID-{hoje:%d%m%y}', (comentarios or '').strip()
    return texto if marca.lower() in texto.lower() else f'{texto} {marca}'.strip()


def _operacao(corpo, ctx):
    """Do botão, do texto ou, se o app não entender o texto, do Hermes."""
    if corpo.get('operacao'):
        return validar(corpo['operacao'], ctx)
    mensagem = str(corpo.get('mensagem') or '').strip()[:1000]
    if corpo.get('lancamentos'):
        # Com um extrato aberto, "do extrato" são todos os lançamentos à vista.
        mensagem = re.sub(r'(?<!\w)(?:d|n)(?:o|esse|este) extrato(?!\w)', '', mensagem, flags=re.I)
    op = interpretar(mensagem, ctx, _hoje(corpo))
    if op:
        return validar(op, ctx)
    if mensagem and hermes.configurado():
        try:
            return validar(hermes.pedir_operacao(mensagem, ctx, _hoje(corpo)), ctx)
        except hermes.HermesIndisponivel as e:
            raise OperacaoInvalida(f'Este pedido precisava do agente, mas {e}. Tente de novo ou peça de outra '
                                   'forma, por exemplo: “quanto gastei este mês?” ou “tudo que for Uber é Transporte”.') from None
    raise OperacaoInvalida(AJUDA)


def _lancamentos(corpo):
    linhas = corpo.get('lancamentos') or []
    if not isinstance(linhas, list) or not all(isinstance(t, dict) for t in linhas):
        raise OperacaoInvalida('Não consegui ler os lançamentos enviados.')
    if len(linhas) > _MAX_LANCAMENTOS:
        raise OperacaoInvalida(f'São lançamentos a mais de uma vez. O limite é {_MAX_LANCAMENTOS}.')
    return linhas


def _numero(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _de_despesa(d, fuso=0):
    return {'gravado': consultas.dia_local(d.get('criado_em'), fuso), 'id': d['id'], 'data': d['data'], 'descricao': d['descricao'], 'valor_original': d['valor_original'],
            'moeda': d['moeda'], 'cambio': d['cambio_eur'], 'valor_eur': d['valor_eur'],
            'pag1': _numero(d['usr1']), 'pag2': _numero(d['usr2']), 'categoria': d['categoria_final'],
            'receita': bool(d['receita']), 'conta_bancaria': d['conta_bancaria'], 'periodo': d['mes_referencia'],
            'comentarios': d['comentarios'] or ''}


def _para_despesa(t, **extra):
    diferenca = round(abs(_numero(t.get('valor_original')) - _numero(t.get('pag1')) - _numero(t.get('pag2'))), 2)
    return {'moeda': t.get('moeda'), 'cambio_eur': t.get('cambio'), 'valor_eur': t.get('valor_eur'),
            'usr1': _numero(t.get('pag1')), 'usr2': _numero(t.get('pag2')), 'diferenca_original': diferenca,
            'status_pago': 'OK' if diferenca < 0.01 else 'NOK', 'categoria_final': t.get('categoria') or NAO_CATEGORIZADO,
            'receita': 1 if t.get('receita') else 0, 'conta_bancaria': t.get('conta_bancaria') or '',
            'mes_referencia': t.get('periodo'), 'comentarios': t.get('comentarios') or '', **extra}


# O que cada mudança pode alterar num lançamento já gravado. O resto fica como está.
_CAMPOS_DA_MUDANCA = {
    'categoria': ('categoria_final', 'receita'), 'receita': ('categoria_final', 'receita'),
    'moeda': ('moeda', 'cambio_eur', 'valor_eur'), 'conta': ('conta_bancaria',), 'mes': ('mes_referencia',),
    'divisao': ('usr1', 'usr2', 'diferenca_original', 'status_pago'), 'comentario': ('comentarios',),
}


def _de_receita(r, fuso):
    return {'gravado': consultas.dia_local(r.get('criado_em'), fuso), 'data': r['data'], 'periodo': r['mes_referencia'],
            'descricao': r['comentarios'] or r['tipo_receita'] or 'Receita', 'categoria': r['tipo_receita'],
            'valor_original': r['valor_original'], 'moeda': r['moeda_original'], 'valor_eur': r['valor_eur'],
            'conta_bancaria': r['conta_bancaria'], 'receita': True, 'comentarios': r['comentarios']}


def _regras(linhas):
    """O que o usuário ensinou: a descrição e, se o pedido foi só por texto, o próprio texto.
    Um texto que acabou com categorias diferentes não ensina nada."""
    regras, conflito = {}, set()
    for t in linhas:
        categoria = t.get('categoria')
        if not t.get('mudou') or not categoria or categoria == NAO_CATEGORIZADO:
            continue
        for padrao in {str(t.get('descricao') or '').lower().strip(), _normalizar(t.get('regra'))}:
            if len(padrao) >= 3 and regras.setdefault(padrao, categoria) != categoria:
                conflito.add(padrao)
    return {p: c for p, c in regras.items() if p not in conflito}


@bp.route('/api/sid/mensagem', methods=['POST'])
@login_required
def mensagem():
    """Responde ou propõe. Nada muda sem `confirmado`, que só vale para o extrato aberto: o resto tem rota própria."""
    user = session['user_email']
    corpo = request.get_json(silent=True) or {}
    ctx = db.contexto(user)
    op = _operacao(corpo, ctx)
    linhas = _lancamentos(corpo)
    if op['acao'] == 'conversa':
        return jsonify({'resposta': op['resposta'] or AJUDA})
    if op['acao'] in ('gravar', 'desfazer'):
        return jsonify({'acao': op['acao']})
    if op['acao'] == 'consultar':
        return jsonify(areas_dados.responder(user, op, ctx, _hoje(corpo)) if op.get('area')
                       else _consultar(user, op, corpo, linhas))
    if op['acao'] == 'lancar':
        return jsonify(_propor_lancamento(user, op['lancamento'], corpo, ctx))
    if linhas:
        return jsonify(_no_extrato(linhas, op, ctx) if corpo.get('confirmado') is True
                       else _propor_no_extrato(linhas, op, ctx))
    return jsonify(_propor_nos_gravados(user, op, ctx, _fuso(corpo)))


def _consultar(user, op, corpo, linhas):
    if linhas and re.search(r'(?<!\w)extrato(?!\w)', str(corpo.get('mensagem')), re.I):
        onde = 'extrato'
    else:
        onde, fuso = 'gravados', _fuso(corpo)
        # As receitas ligadas a uma despesa são cópias dela: contam uma vez.
        linhas = [_de_despesa(d, fuso) for d in get_despesas_mensais(user)] + [
            _de_receita(r, fuso) for r in get_receitas_mensais(user) if not r['despesa_mensal_id']]
    for t in linhas:
        t['busca'] = f'{t.get("descricao") or ""} {t.get("comentarios") or ""}'
    return consultas.responder(linhas, op, onde)


def _propor_lancamento(user, novo, corpo, ctx):
    t, _, sugestao = lancar.montar(user, novo, ctx, _hoje(corpo), db.moedas_das_contas(user))
    partes = [consultas.dinheiro(t['moeda'], t['valor_original']), f'data {dia_br(t["data"])}',
              f'categoria {t["categoria"]}']
    if t['periodo'] != t['data'][:7]:
        partes.append(f'período {mes_br(t["periodo"])}')
    if t['conta_bancaria']:
        partes.append(f'conta {t["conta_bancaria"]}')
    if t['comentarios']:
        partes.append(f'comentário “{t["comentarios"]}”')
    aviso = '' if t['cambio'] is not None else ' Não consegui a cotação agora, por isso fica sem valor em EUR.'
    return {'resposta': f'Lanço esta {"receita" if t["receita"] else "despesa"}? {t["descricao"]}: {", ".join(partes)}.{aviso}',
            'novo': {**novo, 'moeda': t['moeda'], 'data': t['data'], 'mes': t['periodo'], 'categoria': t['categoria'],
                     'receita': t['receita']},
            'sugestao': sugestao}


@bp.route('/api/sid/lancar', methods=['POST'])
@login_required
def lancar_confirmado():
    """Grava o lançamento novo que o usuário acabou de confirmar."""
    user = session['user_email']
    corpo = request.get_json(silent=True) or {}
    _so_confirmado(corpo)
    ctx = db.contexto(user)
    novo = validar({'acao': 'lancar', 'lancamento': corpo.get('lancamento')}, ctx)['lancamento']
    t, achada, _ = lancar.montar(user, novo, ctx, _hoje(corpo), db.moedas_das_contas(user))
    r = save_despesas_mensais_batch(user, [_para_despesa(
        t, data=t['data'], descricao=t['descricao'], valor_original=t['valor_original'],
        comentarios=_marcar(t['comentarios'], _hoje(corpo)))])
    if not r['saved']:
        return jsonify({'resposta': 'Já existe um lançamento igual nesta conta e nesta data. Não gravei outro.'})
    if t['categoria'] not in (NAO_CATEGORIZADO, achada['categoria']):
        db.aprender_agora(user, _regras([{**t, 'mudou': True}]))
    receita = ' Para aparecer em Receitas Mensais, use lá o botão “Sincronizar de Despesas”.' if t['receita'] else ''
    return jsonify({'resposta': f'Lançado em Despesas Mensais: {t["descricao"]}, categoria {t["categoria"]}, '
                                f'período {mes_br(t["periodo"])}, marcado com {_marcar("", _hoje(corpo))}.{receita}',
                    'gravados': 1, 'periodo': t['periodo']})


def _nada(op):
    return {'resposta': f'Não encontrei lançamentos {descrever_filtro(op["filtro"])}.'.replace(' .', '.')}


def _propor_no_extrato(linhas, op, ctx):
    escolhidas = filtrar(linhas, op['filtro'])
    if op['acao'] == 'confirmar_sugestoes':
        escolhidas = confirmar_sugestoes([dict(t) for t in escolhidas], ctx)
        if not escolhidas:
            return {'resposta': 'Não há sugestões por confirmar.'}
        texto = f'Confirmo {plural(len(escolhidas), "sugestão", "sugestões")}?'
    elif not escolhidas:
        return _nada(op)
    else:
        quais = f'{plural(len(escolhidas))} {descrever_filtro(op["filtro"])}'.strip()
        texto = (f'Retiro {quais} deste extrato?' if op['acao'] == 'excluir'
                 else f'Mudo {quais} para: {descrever_mudanca(op["mudar"], ctx)}?')
    return {'resposta': texto, 'confirmar': {'operacao': op, 'extrato': True, 'total': len(escolhidas)},
            'exemplos': _exemplos(escolhidas)}


def _exemplos(linhas):
    return [{k: t.get(k) for k in ('data', 'descricao', 'valor_original', 'moeda', 'categoria')} for t in linhas[:5]]


def _no_extrato(linhas, op, ctx):
    if op['acao'] == 'confirmar_sugestoes':
        feitas = confirmar_sugestoes(filtrar(linhas, op['filtro']), ctx)
        if not feitas:
            return {'resposta': 'Não há sugestões por confirmar.'}
        return {'resposta': f'Confirmei {plural(len(feitas), "sugestão", "sugestões")}.',
                'lancamentos': linhas, 'alterados': len(feitas)}
    escolhidas = filtrar(linhas, op['filtro'])
    if not escolhidas:
        return _nada(op)
    quais = f'{plural(len(escolhidas))} {descrever_filtro(op["filtro"])}'.strip()
    if op['acao'] == 'excluir':
        fora = {id(t) for t in escolhidas}
        return {'resposta': f'Retirei {quais} deste extrato.', 'alterados': len(escolhidas),
                'lancamentos': [t for t in linhas if id(t) not in fora]}
    alterar(escolhidas, op['mudar'], ctx, op['filtro'])
    return {'resposta': f'Mudei {quais}: {descrever_mudanca(op["mudar"], ctx)}.',
            'lancamentos': linhas, 'alterados': len(escolhidas)}


def _propor_nos_gravados(user, op, ctx, fuso):
    if op['acao'] == 'confirmar_sugestoes':
        return {'resposta': 'Não há nenhum extrato aberto com sugestões. Anexe um para começar.'}
    if op['acao'] == 'excluir':
        return {'resposta': 'Não apago lançamentos já gravados. Pode fazê-lo em Despesas Mensais.'}
    if op['filtro'].get('entradas'):
        return {'resposta': 'Nos lançamentos já gravados não sei quais são entradas. Diga a descrição ou a categoria.'}
    escolhidas = filtrar([_de_despesa(d, fuso) for d in get_despesas_mensais(user)], op['filtro'])
    if not escolhidas:
        return _nada(op)
    if len(escolhidas) > _MAX_LANCAMENTOS:
        return {'resposta': f'São {len(escolhidas)} lançamentos. Faça por partes, por exemplo mês a mês.'}
    escolhidas.sort(key=lambda t: str(t['data'] or ''), reverse=True)
    quais = f'{plural(len(escolhidas), "lançamento gravado", "lançamentos gravados")} {descrever_filtro(op["filtro"])}'
    ensina = ' Também passo a categorizar assim os próximos.' if op['mudar'].get('categoria', NAO_CATEGORIZADO) \
        != NAO_CATEGORIZADO else ''
    return {'resposta': f'Encontrei {quais.strip()}.{ensina} Mudo para: {descrever_mudanca(op["mudar"], ctx)}?',
            'confirmar': {'operacao': op, 'ids': [t['id'] for t in escolhidas], 'total': len(escolhidas)},
            'exemplos': _exemplos(escolhidas)}


@bp.route('/api/sid/aplicar', methods=['POST'])
@login_required
def aplicar():
    """Executa nos gravados o que o usuário acabou de confirmar, só nos lançamentos que ele viu."""
    user = session['user_email']
    corpo = request.get_json(silent=True) or {}
    _so_confirmado(corpo)
    ctx = db.contexto(user)
    op = validar(corpo.get('operacao'), ctx)
    if op['acao'] != 'alterar':
        raise OperacaoInvalida('Só posso alterar lançamentos já gravados.')
    ids = {i for i in corpo.get('ids') or [] if type(i) is int}
    gravadas = {d['id']: d for d in get_despesas_mensais(user) if d['id'] in ids}
    linhas = [_de_despesa(d) for d in gravadas.values()]
    if not linhas:
        raise OperacaoInvalida('Esses lançamentos já não existem.')
    alterar(linhas, op['mudar'], ctx, op['filtro'])
    regras = _regras(linhas)
    campos = {c for m in op['mudar'] for c in _CAMPOS_DA_MUDANCA[m]}
    novas = []
    for t in linhas:
        mudado = _para_despesa(t)
        novas.append({**{c: gravadas[t['id']][c] for c in ('id', *db.CAMPOS)}, **{c: mudado[c] for c in campos}})
    alteracao_id = db.gravar_alteracao(user, novas, regras)
    aprendi = ' Da próxima vez já categorizo assim.' if regras else ''
    receitas = (' Para atualizar as Receitas Mensais, use lá o botão “Sincronizar de Despesas”.'
                if any(t['receita'] for t in linhas) else '')
    return jsonify({'resposta': f'Pronto: alterei {plural(len(linhas))}.{aprendi}{receitas}',
                    'alteracao_id': alteracao_id})


@bp.route('/api/sid/desfazer/<int:alteracao_id>', methods=['POST'])
@login_required
def desfazer(alteracao_id):
    _so_confirmado(request.get_json(silent=True) or {})
    r = db.desfazer(session['user_email'], alteracao_id)
    if r is None:
        return jsonify({'error': 'Não há nada para desfazer.'}), 404
    texto = f'Desfeito: repus {plural(r["repostos"])}.'
    if r['mantidos']:
        texto += f' Não mexi em {r["mantidos"]}, porque mudaram ou foram apagados entretanto.'
    return jsonify({'resposta': texto})


@bp.route('/api/sid/gravar', methods=['POST'])
@login_required
def gravar():
    user = session['user_email']
    corpo = request.get_json(silent=True) or {}
    linhas = _lancamentos(corpo)
    if linhas:
        _so_confirmado(corpo)
    if not linhas:
        raise OperacaoInvalida('Não há nenhum extrato por gravar. Anexe um para começar.')
    if any(not normalizar_moeda(t.get('moeda')) for t in linhas):
        return jsonify({'error': 'Falta a moeda de alguns lançamentos. Qual é?'}), 400
    ctx = db.contexto(user)
    validas = set(ctx['despesas'] + ctx['receitas'])
    for t in linhas:
        t['moeda'] = normalizar_moeda(t['moeda'])
        # Sem lista de categorias no cadastro, valem as que a tela oferece por omissão.
        if validas and t.get('categoria') not in validas:
            t['categoria'] = NAO_CATEGORIZADO
    r = save_despesas_mensais_batch(user, [
        _para_despesa(t, data=t.get('data'), descricao=t.get('descricao'), valor_original=t.get('valor_original'),
                      comentarios=_marcar(t.get('comentarios'), _hoje(corpo))) for t in linhas])
    db.aprender_agora(user, _regras(linhas))
    texto = f'Gravei {plural(r["saved"])} em Despesas Mensais, com {_marcar("", _hoje(corpo))} nos comentários.'
    if r['skipped_duplicates']:
        texto += f' {plural(r["skipped_duplicates"])} já existiam e ficaram de fora.'
    return jsonify({'resposta': texto, 'gravados': r['saved']})
