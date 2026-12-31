"""Correções em massa a lançamentos já gravados, com o necessário para as desfazer."""
import json

from db.connection import get_connection
from modules.cadastros.db.usuarios import get_pagador_labels

CAMPOS = ('moeda', 'cambio_eur', 'valor_eur', 'usr1', 'usr2', 'diferenca_original', 'status_pago',
           'categoria_final', 'receita', 'conta_bancaria', 'mes_referencia', 'comentarios')
_TIPOS = ('id int, moeda text, cambio_eur real, valor_eur real, usr1 text, usr2 text, diferenca_original real, '
          'status_pago text, categoria_final text, receita int, conta_bancaria text, mes_referencia text, '
          'comentarios text')


def init_tables():
    conn = get_connection()
    conn.execute('''
        CREATE TABLE IF NOT EXISTS sid_alteracoes (
            id         SERIAL PRIMARY KEY,
            user_email TEXT NOT NULL,
            criada_em  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            antes      JSONB NOT NULL,
            depois     JSONB NOT NULL,
            regras     JSONB NOT NULL,
            desfeita   BOOLEAN NOT NULL DEFAULT FALSE
        )
    ''')
    conn.commit()
    conn.close()


def contexto(user_email):
    """Categorias, contas e pagadores do usuário: o que ele pode citar num pedido."""
    conn = get_connection()
    try:
        def coluna(sql):
            return [r['v'] for r in conn.execute(sql, (user_email,)).fetchall() if r['v']]
        ctx = {
            'despesas': coluna('SELECT DISTINCT despesa AS v FROM cad_despesas WHERE user_email=%s ORDER BY 1'),
            'receitas': coluna('SELECT DISTINCT descricao AS v FROM cad_receitas WHERE user_email=%s ORDER BY 1'),
            'contas': coluna('SELECT DISTINCT descricao AS v FROM cad_contas WHERE user_email=%s ORDER BY 1'),
            'nomes': coluna('SELECT DISTINCT nome AS v FROM cad_usuarios WHERE user_email=%s'),
        }
    finally:
        conn.close()
    rotulos = get_pagador_labels(user_email)
    ctx['pagadores'] = [rotulos.get('label_usr1') or 'Pag1', rotulos.get('label_usr2') or 'Pag2']
    ctx['nomes'] += [r for r in (rotulos.get('label_usr1'), rotulos.get('label_usr2')) if r]
    return ctx


def moedas_das_contas(user_email):
    conn = get_connection()
    try:
        return {r['descricao']: r['moeda'] for r in conn.execute(
            'SELECT descricao, moeda FROM cad_contas WHERE user_email=%s', (user_email,)).fetchall()}
    finally:
        conn.close()


def sem_cotacao(user_email, periodo):
    """Quantas despesas do mês (AAAA-MM) ou ano (AAAA) não têm valor em EUR."""
    conn = get_connection()
    try:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM despesas_mensais WHERE user_email=%s AND LEFT(mes_referencia, %s) = %s "
            "AND COALESCE(receita, 0) = 0 AND (valor_eur IS NULL OR valor_eur::text = 'NaN')",
            (user_email, len(periodo), periodo)).fetchone()['n']
    finally:
        conn.close()


def _ler(conn, user_email, ids):
    return [dict(r) for r in conn.execute(
        f'SELECT id, {", ".join(CAMPOS)} FROM despesas_mensais WHERE user_email=%s AND id = ANY(%s) ORDER BY id',
        (user_email, list(ids))).fetchall()]


def _escrever(conn, user_email, linhas):
    conn.execute(f'''
        UPDATE despesas_mensais d SET {", ".join(f"{c} = n.{c}" for c in CAMPOS)}
        FROM jsonb_to_recordset(%s::jsonb) AS n({_TIPOS})
        WHERE d.id = n.id AND d.user_email = %s
    ''', (_json(linhas), user_email))


def _json(v):
    # REAL antigo pode trazer NaN, que não existe em JSON.
    return json.dumps([{k: None if x != x else x for k, x in linha.items()} for linha in v])


def aprender(conn, user_email, regras):
    """Grava {descrição: categoria} e devolve o que havia antes, para poder desfazer."""
    regras = {p.lower().strip(): c for p, c in regras.items() if p and p.strip()}
    if not regras:
        return []
    antigas = {r['padrao_descricao']: r['categoria'] for r in conn.execute(
        'SELECT padrao_descricao, categoria FROM categorias_aprendidas '
        'WHERE user_email=%s AND padrao_descricao = ANY(%s)', (user_email, list(regras))).fetchall()}
    conn.execute('''
        INSERT INTO categorias_aprendidas (padrao_descricao, categoria, user_email)
        SELECT padrao, categoria, %s FROM jsonb_to_recordset(%s::jsonb) AS n(padrao text, categoria text)
        ON CONFLICT (user_email, padrao_descricao) DO UPDATE SET categoria = EXCLUDED.categoria
    ''', (user_email, _json([{'padrao': p, 'categoria': c} for p, c in regras.items()])))
    return [{'padrao': p, 'antes': antigas.get(p), 'depois': c} for p, c in regras.items()]


def esquecer(conn, user_email, mudadas):
    """Desfaz o que `aprender` devolveu."""
    for r in mudadas:
        chave = (user_email, r['padrao'], r['depois'])
        if r['antes'] is None:
            conn.execute('DELETE FROM categorias_aprendidas '
                         'WHERE user_email=%s AND padrao_descricao=%s AND categoria=%s', chave)
        else:
            conn.execute('UPDATE categorias_aprendidas SET categoria=%s '
                         'WHERE user_email=%s AND padrao_descricao=%s AND categoria=%s', (r['antes'], *chave))


def aprender_agora(user_email, regras):
    conn = get_connection()
    try:
        aprender(conn, user_email, regras)
        conn.commit()
    finally:
        conn.close()


def gravar_alteracao(user_email, linhas, regras):
    """Altera os lançamentos e as regras numa só transação. Devolve o id para desfazer."""
    conn = get_connection()
    try:
        ids = [t['id'] for t in linhas]
        antes = _ler(conn, user_email, ids)
        _escrever(conn, user_email, linhas)
        depois = _ler(conn, user_email, ids)
        mudadas = aprender(conn, user_email, regras)
        row = conn.execute(
            'INSERT INTO sid_alteracoes (user_email, antes, depois, regras) VALUES (%s,%s,%s,%s) RETURNING id',
            (user_email, _json(antes), _json(depois), _json(mudadas))).fetchone()
        conn.commit()
        return row['id']
    finally:
        conn.close()


def desfazer(user_email, alteracao_id):
    """Repõe os lançamentos que não foram mexidos entretanto. None se a alteração não for do usuário."""
    conn = get_connection()
    try:
        # A marca vem primeiro: dois cliques seguidos não desfazem duas vezes.
        alt = conn.execute('''
            UPDATE sid_alteracoes SET desfeita = TRUE WHERE id=%s AND user_email=%s AND NOT desfeita
            RETURNING antes, depois, regras
        ''', (alteracao_id, user_email)).fetchone()
        if not alt:
            return None
        depois = {d['id']: d for d in alt['depois']}
        atuais = {d['id']: d for d in json.loads(_json(_ler(conn, user_email, depois)))}
        # Uma alteração antiga pode não ter todos os campos de hoje: os que faltam ficam como estão.
        repor = [{**atuais[a['id']], **a} for a in alt['antes']
                 if a['id'] in atuais and depois[a['id']].items() <= atuais[a['id']].items()]
        if repor:
            _escrever(conn, user_email, repor)
        esquecer(conn, user_email, alt['regras'])
        conn.commit()
        return {'repostos': len(repor), 'mantidos': len(alt['antes']) - len(repor)}
    finally:
        conn.close()
