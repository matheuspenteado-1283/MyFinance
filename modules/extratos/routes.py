import hashlib
import io
import os
import time
import traceback
from collections import Counter

import pandas as pd
from flask import request, jsonify, send_file, current_app, session

from . import bp
from .parser import process_file, process_despesas_file
from .db import (
    save_category_rule,
    buscar_receita_por_fingerprint,
    criar_receita,
    criar_importacao,
    salvar_linhas_staging,
    confirmar_importacao,
    descartar_importacao,
    promover_receita,
    criar_medicao,
    atualizar_medicao,
)
from .categorizer import Categorizador
from .moeda import aplicar_moeda_e_cambio
from . import agente, fingerprint, anonymizer, validator, recipes, induction, standard
from .errors import ExtratoError, LayoutDesconhecido, SemLancamentos
from config import allowed_file, caminho_upload
from exchange_api import cotacao_ou_none
from modules.auth import login_required
from modules.cadastros.db.contas import get_moeda_conta


def _salvar_upload(file):
    filepath = caminho_upload(current_app.config['UPLOAD_FOLDER'], file.filename)
    file.save(filepath)
    return filepath


def _remover_upload(filepath):
    try:
        if filepath and os.path.exists(filepath):
            os.remove(filepath)
    except OSError:
        pass


def _sha256(filepath):
    h = hashlib.sha256()
    try:
        with open(filepath, 'rb') as f:
            for bloco in iter(lambda: f.read(65536), b''):
                h.update(bloco)
    except OSError:
        return None
    return h.hexdigest()


def _serializar_transacoes(txns):
    saida = []
    for t in txns:
        saida.append({
            'id': t.get('id', f"linha-{t.get('linha_idx')}"),
            'data': t.get('data'),
            'descricao': t.get('descricao'),
            'valor_original': t.get('valor_original'),
            'moeda': t.get('moeda'),
            'cambio': t.get('cambio', 1.0),
            'valor_eur': t.get('valor_eur'),
            'saldo': t.get('saldo'),
            'is_debit': t.get('is_debit', False),
            'receita': t.get('receita', not t.get('is_debit', False)),
            'categoria': t.get('categoria', 'Não Categorizado'),
            'pag1': t.get('pag1'),
            'pag2': t.get('pag2'),
            'suspeita': t.get('suspeita', False),
            'motivos': t.get('motivos', []),
            'linha_idx': t.get('linha_idx'),
        })
    return saida


def _marcar_suspeitas(txns, resultado):
    suspeitas = set(resultado.linhas_suspeitas)
    for t in txns:
        t['suspeita'] = t.get('linha_idx') in suspeitas


def _ler_arquivo(file, user, conta, limite, reler):
    """O agente lê e o app converte. Sem agente, ainda se tenta a leitura antiga, e o usuário fica a saber."""
    filepath = _salvar_upload(file)
    try:
        with open(filepath, 'rb') as f:
            dados = f.read()
        try:
            return agente.ler(dados, user, conta, limite, reler)
        except (agente.AgenteIndisponivel, SemLancamentos) as e:
            antigas = process_file(filepath)
            if not antigas:
                raise
            for t in antigas:
                t.setdefault('receita', not t['is_debit'])
            motivo = f'o agente não leu este arquivo ({e.mensagem.rstrip(".")})'
            return antigas, {'como': 'leitura antiga', 'avisos': [f'{motivo}: usei a leitura antiga, confira valores e sinais']}
    finally:
        _remover_upload(filepath)


@bp.route('/upload', methods=['POST'])
@login_required
def upload_file():
    if 'files[]' not in request.files:
        return jsonify({'error': 'Nenhum arquivo enviado'}), 400

    files = request.files.getlist('files[]')

    if not files or all(file.filename == '' for file in files):
        return jsonify({'error': 'Nenhum arquivo selecionado'}), 400

    user_email = session['user_email']
    conta = request.form.get('conta_bancaria')
    limite = time.monotonic() + agente.TEMPO_TOTAL
    all_transactions, leituras, falhas = [], [], []

    for file in files:
        if not file:
            continue
        try:
            txns, info = _ler_arquivo(file, user_email, conta, limite, request.form.get('reler') == '1')
            all_transactions.extend(txns)
            leituras.append({'arquivo': file.filename, 'lancamentos': len(txns), **info})
        except agente.AgenteIndisponivel as e:
            falhas.append({'arquivo': file.filename, 'motivo': f'O agente não leu este arquivo: {e.mensagem}.'})
        except ExtratoError as e:
            falhas.append({'arquivo': file.filename, 'motivo': e.mensagem})
        except Exception as e:
            # Sem o conteúdo do extrato no log: só o tipo do erro e onde foi.
            onde = traceback.extract_tb(e.__traceback__)[-1]
            print(f'[extratos] erro ao ler: {type(e).__name__} em {os.path.basename(onde.filename)}:{onde.lineno}', flush=True)
            falhas.append({'arquivo': file.filename, 'motivo': 'Houve um erro meu ao ler este arquivo.'})

    if not all_transactions:
        varios = len(falhas) > 1
        return jsonify({
            'error': ' '.join(f'{f["arquivo"]}: {f["motivo"]}' if varios else f['motivo'] for f in falhas)
                     or 'Não encontrei lançamentos.',
            'transactions': [], 'falhas': falhas,
        }), 400

    aplicar_moeda_e_cambio(all_transactions, get_moeda_conta(user_email, conta))

    categorizador = Categorizador.do_usuario(user_email)
    for t in all_transactions:
        t.update(categorizador.classificar(t['descricao'], t.get('receita')))

    try:
        medicao_id = criar_medicao(user_email, Counter(t['origem'] for t in all_transactions))
    except Exception:  # a medição é acessória: nunca impede a importação
        traceback.print_exc()
        medicao_id = None

    return jsonify({
        'message': f'Extração concluída: {len(all_transactions)} transações processadas.',
        'transactions': all_transactions,
        'medicao_id': medicao_id,
        'leituras': leituras,
        'falhas': falhas,
    }), 200


@bp.route('/extratos/cotacoes', methods=['POST'])
@login_required
def cotacoes():
    """Cotação para EUR de cada item {data, moeda}, ou null quando não a há."""
    itens = (request.get_json(silent=True) or {}).get('itens') or []
    return jsonify({'cotacoes': [
        cotacao_ou_none(i.get('data') or 'latest', i.get('moeda')) for i in itens
    ]})


@bp.route('/extratos/medicoes/<int:medicao_id>', methods=['POST'])
@login_required
def fechar_medicao(medicao_id):
    corpo = request.get_json(silent=True) or {}
    contagens = [corpo.get(k, 0) for k in ('confirmadas', 'corrigidas', 'nao_categorizadas')]
    if not all(type(n) is int and n >= 0 for n in contagens):
        return jsonify({'error': 'Contagens inválidas'}), 400
    if not atualizar_medicao(session['user_email'], medicao_id, *contagens):
        return jsonify({'error': 'Medição não encontrada'}), 404
    return jsonify({'status': 'ok'})


@bp.route('/save_category', methods=['POST'])
@login_required
def save_category():
    data = request.json
    description = data.get('description')
    category = data.get('category')
    if description and category:
        save_category_rule(description, category, session['user_email'])
        return jsonify({'status': 'ok'})
    return jsonify({'error': 'Dados inválidos'}), 400


@bp.route('/export', methods=['POST'])
def export_data():
    data = request.json
    transactions = data.get('transactions', [])

    if not transactions:
        return jsonify({'error': 'Nenhuma transação enviada'}), 400

    for t in transactions:
        p1 = float(t.get('pag1', 0))
        p2 = float(t.get('pag2', 0))
        orig = float(t.get('valor_original', 0))
        diff = abs((p1 + p2) - orig)
        t['diferenca'] = round(diff, 2)
        t['status'] = 'OK' if diff < 0.01 else 'NOK'

    df = pd.DataFrame(transactions)
    cols = ['data', 'descricao', 'valor_original', 'moeda', 'cambio', 'valor_eur', 'pag1', 'pag2', 'diferenca', 'status', 'categoria']
    cols = [c for c in cols if c in df.columns]
    df = df[cols]

    df.rename(columns={
        'data': 'Data',
        'descricao': 'Descrição',
        'valor_original': 'Valor Original',
        'moeda': 'Moeda Original',
        'cambio': 'Câmbio EUR',
        'valor_eur': 'Valor Final (EUR)',
        'pag1': 'Pag1',
        'pag2': 'Pag2',
        'diferenca': 'Diferença Original',
        'status': 'Status Pago',
        'categoria': 'Categoria Final',
    }, inplace=True)

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Extratos')
    output.seek(0)

    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name='Extratos_Processados.xlsx',
    )


# ─────────────────────────────────────────────────────────────────────────────
# Novo fluxo (Fases 1-5): orquestrador com score, receita, revisão
# ─────────────────────────────────────────────────────────────────────────────

@bp.route('/extratos/importar', methods=['POST'])
@login_required
def importar():
    user = session['user_email']
    resultados = []

    if 'files[]' not in request.files:
        return jsonify({'erro': 'arquivos_obrigatorios',
                        'mensagem': 'Nenhum arquivo enviado'}), 400

    for file in request.files.getlist('files[]'):
        if not file or not allowed_file(file.filename):
            continue
        filepath = _salvar_upload(file)
        try:
            resultados.append(_processar(filepath, file.filename, user,
                                         request.form.get('conta_bancaria')))
        except ExtratoError as e:
            importacao_id = _criar_importacao_falha(user, file.filename, e)
            resultados.append({**e.to_dict(), 'importacao_id': importacao_id,
                               'arquivo': file.filename})
        except Exception as e:
            importacao_id = _criar_importacao_falha(user, file.filename, e)
            resultados.append({'erro': 'erro_extrato', 'mensagem': str(e),
                               'importacao_id': importacao_id,
                               'arquivo': file.filename})
        finally:
            _remover_upload(filepath)

    if all('erro' in r for r in resultados):
        return jsonify({'importacoes': resultados}), 422
    return jsonify({'importacoes': resultados}), 200


def _criar_importacao_falha(user, nome, erro):
    try:
        return criar_importacao(user, nome, status='descartada', total_linhas=0)
    except Exception:
        return None


def _processar(filepath, nome, user, conta):
    txns = standard.try_parse(filepath)
    receita = None

    if txns is None:
        fp, evid = fingerprint.compute(filepath)
        receita = buscar_receita_por_fingerprint(fp)

        if receita is None:
            sample = anonymizer.build_sample(filepath)
            spec = induction.induzir(sample)
            if spec is None:
                raise LayoutDesconhecido(
                    'Não foi possível identificar as colunas deste extrato.',
                    detalhe={'fingerprint': fp, 'evidencia': evid},
                )
            receita = criar_receita(fp, spec, origem='llm', criada_por=user)

        txns = recipes.apply(receita['spec'], filepath)

    ctx = validator.contexto_do_arquivo(filepath)
    res = validator.validate(txns, **ctx)
    _marcar_suspeitas(txns, res)

    precisa_revisao = (
        receita is None
        or receita['status'] != 'verified'
        or res.score < validator.LIMIAR_AUTO
    )

    checks_payload = [c.__dict__ for c in res.checks]
    importacao_id = criar_importacao(
        user, nome,
        arquivo_sha256=_sha256(filepath),
        fingerprint=(receita or {}).get('fingerprint'),
        receita_id=(receita or {}).get('id'),
        conta_bancaria=conta,
        score=res.score,
        checks=checks_payload,
        total_linhas=len(txns),
        status='pendente',
    )
    salvar_linhas_staging(importacao_id, txns)

    return {
        'importacao_id': importacao_id,
        'arquivo': nome,
        'receita': _receita_resumo(receita),
        'score': res.score,
        'precisa_revisao': precisa_revisao,
        'checks': checks_payload,
        'linhas_suspeitas': res.linhas_suspeitas,
        'total_linhas': len(txns),
        'transacoes': _serializar_transacoes(txns),
    }


def _receita_resumo(receita):
    if not receita:
        return None
    return {
        'id': receita['id'],
        'status': receita['status'],
        'origem': receita['origem'],
        'banco_label': receita['banco_label'],
    }


@bp.route('/extratos/importacoes/<int:importacao_id>/confirmar', methods=['POST'])
@login_required
def confirmar(importacao_id):
    importacao = confirmar_importacao(importacao_id, session['user_email'])
    if importacao is None:
        return jsonify({'error': 'Importação não encontrada'}), 404
    if importacao['receita_id']:
        promover_receita(importacao['receita_id'])
    return jsonify({'status': 'ok'})


@bp.route('/extratos/importacoes/<int:importacao_id>/descartar', methods=['POST'])
@login_required
def descartar(importacao_id):
    if not descartar_importacao(importacao_id, session['user_email']):
        return jsonify({'error': 'Importação não encontrada'}), 404
    return jsonify({'status': 'ok'})
