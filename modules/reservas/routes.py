import os
import io
import pandas as pd
from flask import request, jsonify, send_file, session, current_app
from werkzeug.utils import secure_filename

from . import bp
from exchange_api import CotacaoIndisponivel, get_exchange_rate
from .db import (
    get_all_posicoes, add_posicao, update_posicao, delete_posicao, clear_posicoes,
    get_mensal, upsert_mensal, delete_mensal, get_resumo, _mes_atual,
)
from modules.investimentos.db import get_mensal as get_mensal_investimentos


# ── Posições ────────────────────────────────────────────────────────────────

@bp.route('/api/reservas/posicoes', methods=['GET'])
def api_get_posicoes():
    if 'user_email' not in session:
        return jsonify({'error': 'Não logado'}), 401
    return jsonify(get_all_posicoes(session['user_email']))


@bp.route('/api/reservas/posicoes', methods=['POST'])
def api_post_posicao():
    if 'user_email' not in session:
        return jsonify({'error': 'Não logado'}), 401
    d = request.json or {}
    add_posicao(
        session['user_email'], d.get('banco'), d.get('tp_reserva'),
        d.get('moeda', 'BRL'), d.get('data_inicio'), d.get('valor_investido_inicial'),
    )
    return jsonify({'status': 'ok'})


@bp.route('/api/reservas/posicoes/<int:pos_id>', methods=['PUT'])
def api_put_posicao(pos_id):
    if 'user_email' not in session:
        return jsonify({'error': 'Não logado'}), 401
    d = request.json or {}
    update_posicao(
        pos_id, session['user_email'], d.get('banco'), d.get('tp_reserva'),
        d.get('moeda', 'BRL'), d.get('data_inicio'), d.get('valor_investido_inicial'),
    )
    return jsonify({'status': 'ok'})


@bp.route('/api/reservas/posicoes/<int:pos_id>', methods=['DELETE'])
def api_delete_posicao(pos_id):
    if 'user_email' not in session:
        return jsonify({'error': 'Não logado'}), 401
    delete_posicao(pos_id, session['user_email'])
    return jsonify({'status': 'ok'})


@bp.route('/api/reservas/posicoes/<int:pos_id>/mensal', methods=['GET'])
def api_get_mensal(pos_id):
    if 'user_email' not in session:
        return jsonify({'error': 'Não logado'}), 401
    return jsonify(get_mensal(pos_id))


@bp.route('/api/reservas/posicoes/<int:pos_id>/mensal', methods=['POST'])
def api_post_mensal(pos_id):
    if 'user_email' not in session:
        return jsonify({'error': 'Não logado'}), 401
    d = request.json or {}
    upsert_mensal(
        pos_id, session['user_email'], d.get('mes_referencia') or _mes_atual(),
        d.get('valor_mercado'), d.get('aporte_mes'), d.get('resgate_mes'), d.get('taxa_mes'),
    )
    return jsonify({'status': 'ok'})


@bp.route('/api/reservas/mensal/<int:snapshot_id>', methods=['DELETE'])
def api_delete_mensal(snapshot_id):
    if 'user_email' not in session:
        return jsonify({'error': 'Não logado'}), 401
    delete_mensal(snapshot_id, session['user_email'])
    return jsonify({'status': 'ok'})


@bp.route('/api/reservas/resumo', methods=['GET'])
def api_get_resumo():
    if 'user_email' not in session:
        return jsonify({'error': 'Não logado'}), 401
    moeda_base = request.args.get('moeda_base')
    return jsonify(get_resumo(session['user_email'], moeda_base))


# ── Upload/Export em massa ──────────────────────────────────────────────────

@bp.route('/api/upload_reservas', methods=['POST'])
def api_upload_reservas():
    if 'user_email' not in session:
        return jsonify({'error': 'Não logado'}), 401
    if 'file' not in request.files:
        return jsonify({'error': 'Nenhum arquivo'}), 400
    file = request.files['file']
    filepath = os.path.join(current_app.config['UPLOAD_FOLDER'], secure_filename(file.filename))
    file.save(filepath)
    try:
        filename = file.filename.lower()
        df = pd.read_excel(filepath) if filename.endswith(('.xls', '.xlsx')) else pd.read_csv(filepath)
        linhas = []
        for _, row in df.iterrows():
            valor_inv = float(row.get('valor_inv', row.get('Valor Investimento', 0)) or 0)
            qtd = float(row.get('qtd', row.get('Quantidade', 1)) or 1)
            data_inicio = str(row.get('data_inv', row.get('Data Investimento', '')) or '')
            tp_reserva = row.get('tp_reserva', row.get('Tipo Reserva', row.get('Tipo Investimento', '')))
            moeda = str(row.get('moeda', row.get('Moeda', 'BRL')))
            valor_atual = float(row.get('valor_atual', row.get('Valor Atual', 0)) or 0)
            aporte = float(row.get('aporte', row.get('Aporte', 0)) or 0)
            taxa = float(row.get('taxa', row.get('Taxa', 0)) or 0)
            mes_referencia = data_inicio[:7] if len(data_inicio) >= 7 else _mes_atual()
            # Pede já as cotações: se alguma faltar, as reservas existentes não são apagadas.
            get_exchange_rate(data_inicio[:10] or 'latest', moeda)
            get_exchange_rate(f'{mes_referencia}-01', moeda)
            linhas.append((
                (str(row.get('banco', row.get('Banco', ''))), str(tp_reserva), moeda,
                 data_inicio, valor_inv * qtd),
                (mes_referencia, valor_atual, aporte, 0, taxa),
            ))
        clear_posicoes(session['user_email'])
        for posicao, mensal in linhas:
            pos_id = add_posicao(session['user_email'], *posicao)
            upsert_mensal(pos_id, session['user_email'], *mensal)
        os.remove(filepath)
        return jsonify({'status': 'ok'})
    except CotacaoIndisponivel:
        if os.path.exists(filepath):
            os.remove(filepath)
        raise
    except Exception as e:
        if os.path.exists(filepath):
            os.remove(filepath)
        return jsonify({'error': str(e)}), 400


@bp.route('/api/export_reservas', methods=['GET'])
def api_export_reservas():
    if 'user_email' not in session:
        return jsonify({'error': 'Não logado'}), 401
    posicoes = get_all_posicoes(session['user_email'])

    df_posicoes = pd.DataFrame(posicoes)
    if not df_posicoes.empty:
        df_posicoes = df_posicoes.drop(columns=['user_email', 'ativo'], errors='ignore')
        df_posicoes.rename(columns={
            'id': 'ID', 'banco': 'Banco', 'tp_reserva': 'Tipo Reserva', 'moeda': 'Moeda',
            'data_inicio': 'Data Início', 'valor_investido_inicial': 'Valor Investido Inicial',
            'criado_em': 'Criado Em', 'valor_atual': 'Valor Atual', 'custo_acumulado': 'Custo Acumulado',
            'pnl_total': 'P&L Total', 'pnl_mensal': 'P&L Mês', 'pct_rentabilidade': '% Rentabilidade',
            'qtd_meses': 'Meses Registrados', 'origem': 'Origem',
        }, inplace=True)

    historico_rows = []
    for pos in posicoes:
        snaps = get_mensal_investimentos(pos['id']) if pos.get('origem') == 'investimentos' else get_mensal(pos['id'])
        for snap in snaps:
            historico_rows.append({
                'Posição ID': pos['id'], 'Banco': pos.get('banco'), 'Tipo': pos.get('tp_reserva'),
                'Mês': snap.get('mes_referencia'), 'Valor de Mercado': snap.get('valor_mercado'),
                'Aporte': snap.get('aporte_mes'), 'Resgate': snap.get('resgate_mes'),
                'Taxa': snap.get('taxa_mes'), 'Custo Acumulado': snap.get('custo_acumulado'),
                'P&L Mês': snap.get('pnl_mensal'),
            })
    df_historico = pd.DataFrame(historico_rows)

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df_posicoes.to_excel(writer, index=False, sheet_name='Posições')
        df_historico.to_excel(writer, index=False, sheet_name='Histórico Mensal')
    output.seek(0)
    return send_file(output, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name='Reservas.xlsx')
