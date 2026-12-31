"""As rotas da conversa com o agente: mensagem, planilha, confirmar, cancelar, desfazer e limpar."""
import csv
import logging
import uuid

import psycopg2
from flask import jsonify, request, session

from modules.auth import login_required
from modules.extratos.abrir import abrir as abrir_arquivo
from modules.extratos.errors import ExtratoError

from . import agente, bp, conversas, db, hermes
from .comandos import interpretar
from .ferramentas import Sessao, apresentar
from .operacoes import OperacaoInvalida, plural
from .routes import AJUDA, _fuso, _hoje, _lancamentos, _marcar, _so_confirmado, responder_sem_agente
from .sigilo import Cofre, dados_de_acesso
from .tabelas import AREAS

logger = logging.getLogger(__name__)
_MAX_MENSAGEM, _MAX_LINHAS, _MAX_COLUNAS, _MAX_GUARDADAS = 4000, 20_000, 100, 80


def _corpo():
    c = request.get_json(silent=True)
    return c if isinstance(c, dict) else {}


@bp.route('/api/sid/mensagem', methods=['POST'])
@login_required
def mensagem():
    """Conversa com o agente. Responde ou propõe: nada muda aqui."""
    user, corpo = session['user_email'], _corpo()
    if corpo.get('operacao') or not hermes.configurado():
        return jsonify(responder_sem_agente(user, corpo))
    texto = str(corpo.get('mensagem') or '').strip()[:_MAX_MENSAGEM]
    continuar = corpo.get('continuar') is True
    if not texto and not continuar:
        raise OperacaoInvalida(AJUDA)
    c = conversas.abrir(user, corpo.get('conversa'))
    estado = c['estado']
    if not continuar:
        if c['proposta']:
            conversas.nota(c, 'O usuário não confirmou a proposta anterior, que deixou de valer. Se ele a quiser, proponha de novo.')
        c['proposta'] = None
        estado.update(passos=0, vazias=0, em_curso=None)
    s = Sessao(user, db.contexto(user), _hoje(corpo), _fuso(corpo), _lancamentos(corpo), c['planilha'])
    cofre = Cofre(dados_de_acesso(user), estado.get('guardados') or [])
    if not continuar:
        c['mensagens'].append({'role': 'user', 'content': cofre.ocultar(texto)})
    turno = agente.Turno(s, c, cofre, lambda comentario: _marcar(comentario, _hoje(corpo)))
    em_curso = estado.get('em_curso') or {}
    turno.proposta, turno.acao = em_curso.get('proposta'), em_curso.get('acao')
    r, falha = None, None
    try:
        r = turno.correr()
    except hermes.HermesIndisponivel as e:
        falha = str(e)
        conversas.nota(c, 'O usuário não chegou a receber resposta a este pedido.')
    acabou = r is not None or falha
    estado['guardados'] = cofre.guardados
    estado['em_curso'] = None if acabou else {'proposta': turno.proposta, 'acao': turno.acao}
    saida = {'conversa': c['id']}
    if falha:
        saida.update(_sem_resposta(user, corpo, texto, falha))
    elif r is None:
        saida['continuar'] = True
    else:
        saida.update(resposta=r, agente=True)
        if turno.proposta:
            c['proposta'] = {**turno.proposta, 'id': uuid.uuid4().hex}
            saida['proposta'] = {'id': c['proposta']['id'], **apresentar(turno.proposta)}
        elif turno.acao:
            saida['acao'] = turno.acao
            if turno.acao == 'desfazer' and (ultima := conversas.ultima(user)):
                saida['operacao_id'] = ultima['id']
                saida['o_que'] = _feito(_contar(ultima['passos']), 'Desfaço')
    c['mensagens'] = c['mensagens'][-_MAX_GUARDADAS:]
    conversas.guardar(c)
    return jsonify(saida)


def _sem_resposta(user, corpo, texto, motivo):
    """O agente falhou. Um pedido simples ainda se resolve no app; o resto diz a verdade."""
    op = interpretar(texto, db.contexto(user), _hoje(corpo)) if texto else None
    if op:
        try:
            r = responder_sem_agente(user, {**corpo, 'operacao': None}, op)
        except OperacaoInvalida as e:
            r = {'resposta': str(e)}
        if r.get('resposta'):
            r['resposta'] = f'O agente não respondeu ({motivo}), por isso tratei eu deste pedido. {r["resposta"]}'
        return r
    return {'resposta': f'O agente não respondeu: {motivo}. Nada foi alterado. Tente de novo.', 'agente': True, 'falhou': True}


@bp.route('/api/sid/planilha', methods=['POST'])
@login_required
def planilha():
    """Guarda a planilha na conversa, para o agente a consultar e cruzar com os dados."""
    user, arquivo = session['user_email'], request.files.get('arquivo')
    if not arquivo:
        raise OperacaoInvalida('Não recebi a planilha. Anexe-a de novo.')
    if not hermes.configurado():
        raise OperacaoInvalida('O ajuste por planilha precisa do agente, que não está ligado.')
    try:
        folhas = abrir_arquivo(arquivo.read())
    except ExtratoError as e:
        return jsonify({'error': str(e)}), 400
    tabelas = [[[_celula(v) for v in linha[:_MAX_COLUNAS]] for linha in f.linhas] if f.tipo == 'tabela' else
               _em_colunas([linha.texto for linha in f.linhas]) for f in folhas if f.tipo != 'imagem']
    total = sum(map(len, tabelas))
    if not total:
        return jsonify({'error': 'Uma imagem não dá para cruzar com os dados. Envie a planilha em Excel ou CSV.'}), 400
    if total > _MAX_LINHAS:
        return jsonify({'error': f'A planilha tem {total} linhas. O limite é {_MAX_LINHAS}: divida-a em partes.'}), 400
    c = conversas.abrir(user, request.form.get('conversa'))
    c['planilha'], c['proposta'] = tabelas, None
    conversas.nota(c, 'O usuário anexou uma planilha nova, que substitui a anterior.')
    conversas.guardar(c, com_planilha=True)
    return jsonify({'conversa': c['id'], 'linhas': total, 'folhas': len(tabelas)})


def _em_colunas(textos):
    """O leitor de extratos só vê tabela a partir de três colunas; uma planilha pode ter duas."""
    textos = [t for t in textos if t.strip()]
    for separador in (';', '\t', ',', '|'):
        linhas = list(csv.reader(textos, delimiter=separador))
        larguras = [len(x) for x in linhas]
        comum = max(set(larguras), key=larguras.count, default=1)
        if comum > 1 and larguras.count(comum) >= 0.8 * len(larguras):
            return [[c.strip()[:500] for c in x[:_MAX_COLUNAS]] for x in linhas]
    return [[t] for t in textos]


def _celula(v):
    if isinstance(v, bool) or v is None:
        return '' if v is None else v
    if isinstance(v, (int, float)):
        return v
    if hasattr(v, 'strftime'):
        # Datas do Excel trazem uma hora a zeros que ninguém escreveu.
        return v.isoformat(sep=' ')[:16].replace(' 00:00', '') if hasattr(v, 'hour') and hasattr(v, 'year') else str(v)
    return str(v)[:500]


def _contar(passos):
    totais = {}
    for p in passos:
        chave = (p['tipo'], p['area'])
        totais[chave] = totais.get(chave, 0) + len(p['linhas'])
    return totais


_FEITO = {'inserir': 'inseri', 'alterar': 'alterei', 'apagar': 'apaguei'}
_NOMES = {'inserir': 'a inserção de', 'alterar': 'a alteração de', 'apagar': 'a remoção de'}


def _feito(totais, inicio):
    partes = [f'{(_NOMES if inicio == "Desfaço" else _FEITO)[tipo]} {plural(n, "linha", "linhas")} em {AREAS[area].titulo}'
              for (tipo, area), n in totais.items()]
    return f'{inicio} ' + (', '.join(partes[:-1]) + ' e ' if len(partes) > 1 else '') + partes[-1]


def _anotar(user, corpo, texto):
    conversas.anotar(user, corpo.get('conversa'), texto)


@bp.route('/api/sid/confirmar', methods=['POST'])
@login_required
def confirmar():
    """Executa a proposta que o usuário viu e confirmou, e só essa."""
    user, corpo = session['user_email'], _corpo()
    _so_confirmado(corpo)
    p = conversas.tirar_proposta(user, corpo.get('conversa'), corpo.get('proposta'))
    if not p:
        raise OperacaoInvalida('Essa proposta já não está de pé. Peça de novo, por favor. Não mudei nada.')
    if any(x['area'] == 'extrato' for x in p['passos']):
        # O extrato por gravar vive no navegador: é lá que se muda.
        mudar = [{'id': t['id'], **t['depois']} for x in p['passos'] if x['tipo'] == 'alterar' for t in x['linhas']]
        retirar = [t['id'] for x in p['passos'] if x['tipo'] == 'apagar' for t in x['linhas']]
        feitos = [f'mudei {plural(len(mudar))}'] * bool(mudar) + [f'retirei {plural(len(retirar))}'] * bool(retirar)
        texto = f'Pronto: {" e ".join(feitos)} no extrato.'
        _anotar(user, corpo, f'O usuário confirmou. {texto} Ainda falta gravar o extrato.')
        return jsonify({'resposta': texto, 'extrato': {'mudar': mudar, 'retirar': retirar}})
    try:
        r = conversas.aplicar(user, p)
    except conversas.JaMudou as e:
        raise OperacaoInvalida(str(e)) from None
    except psycopg2.Error as e:
        logger.warning('[sid] proposta recusada pelo banco: %s', type(e).__name__)
        _anotar(user, corpo, 'O usuário confirmou, mas o banco recusou e nada foi gravado.')
        raise OperacaoInvalida('O banco recusou esta alteração, por isso não gravei nada. '
                               'Peça de novo, que eu consulto outra vez os dados.') from None
    if not r['id']:
        texto = 'Essas linhas mudaram ou foram apagadas entretanto, por isso não mexi em nada. Peça de novo, por favor.'
    else:
        texto = _feito(_contar(r['passos']), 'Pronto:') + '.'
        if r['mudaram']:
            texto += f' Não mexi em {r["mudaram"]}, porque mudaram ou foram apagadas entretanto.'
        if r['receitas']:
            texto += ' Para atualizar as Receitas Mensais, use lá o botão “Sincronizar de Despesas”.'
    _anotar(user, corpo, f'O usuário confirmou. {texto}')
    return jsonify({'resposta': texto, 'operacao_id': r['id'], 'areas': sorted({x['area'] for x in r['passos']})})


@bp.route('/api/sid/cancelar', methods=['POST'])
@login_required
def cancelar():
    user, corpo = session['user_email'], _corpo()
    if conversas.tirar_proposta(user, corpo.get('conversa'), corpo.get('proposta')):
        _anotar(user, corpo, 'O usuário cancelou a proposta. Nada mudou.')
    return jsonify({'ok': True})


@bp.route('/api/sid/desfazer_operacao/<int:op_id>', methods=['POST'])
@login_required
def desfazer_operacao(op_id):
    user, corpo = session['user_email'], _corpo()
    _so_confirmado(corpo)
    try:
        r = conversas.desfazer(user, op_id)
    except conversas.JaMudou as e:
        raise OperacaoInvalida(str(e)) from None
    except psycopg2.Error as e:
        logger.warning('[sid] desfazer recusado pelo banco: %s', type(e).__name__)
        raise OperacaoInvalida('Não consegui desfazer, porque os dados mudaram entretanto. Ficou tudo como estava.') from None
    if r is None:
        return jsonify({'error': 'Não há nada para desfazer.'}), 404
    texto = f'Desfeito: repus {plural(r["repostos"], "linha", "linhas")}.'
    if r['mantidos']:
        texto += f' Não mexi em {r["mantidos"]}, porque mudaram ou foram apagadas entretanto.'
    _anotar(user, corpo, f'O usuário desfez a última operação. {texto}')
    return jsonify({'resposta': texto, 'areas': r['areas']})


@bp.route('/api/sid/limpar', methods=['POST'])
@login_required
def limpar():
    if conversa := _corpo().get('conversa'):
        conversas.apagar(session['user_email'], conversa)
    return jsonify({'ok': True})
