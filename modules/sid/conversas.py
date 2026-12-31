"""A conversa com o agente e o que ele tem à espera do sim do usuário. É o único sítio que grava o que o agente propõe."""
import json

from db.connection import get_connection

from . import db
from .tabelas import AREAS

_DIAS = 7


class JaMudou(ValueError):
    pass


def init_tables():
    conn = get_connection()
    conn.execute('''
        CREATE TABLE IF NOT EXISTS sid_conversas (
            id            TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
            user_email    TEXT NOT NULL,
            mensagens     JSONB NOT NULL DEFAULT '[]',
            estado        JSONB NOT NULL DEFAULT '{}',
            planilha      JSONB,
            proposta      JSONB,
            atualizada_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS sid_operacoes (
            id         SERIAL PRIMARY KEY,
            user_email TEXT NOT NULL,
            criada_em  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            passos     JSONB NOT NULL,
            regras     JSONB NOT NULL,
            desfeita   BOOLEAN NOT NULL DEFAULT FALSE
        )
    ''')
    conn.commit()
    conn.close()


def _json(v):
    """JSON que o PostgreSQL aceita: sem NaN e sem o caráter nulo."""
    def limpo(x):
        if isinstance(x, dict):
            return {k: limpo(y) for k, y in x.items()}
        if isinstance(x, (list, tuple)):
            return [limpo(y) for y in x]
        if isinstance(x, float) and (x != x or x in (float('inf'), float('-inf'))):
            return None
        return x.replace('\x00', '') if isinstance(x, str) else x
    return json.dumps(limpo(v), ensure_ascii=False, default=str)


def abrir(user, conversa_id):
    """A conversa do usuário, ou uma nova."""
    conn = get_connection()
    try:
        r = conversa_id and conn.execute('SELECT * FROM sid_conversas WHERE id=%s AND user_email=%s',
                                         (str(conversa_id), user)).fetchone()
        if r:
            return dict(r)
        conn.execute("DELETE FROM sid_conversas WHERE user_email=%s AND atualizada_em < NOW() - %s * INTERVAL '1 day'", (user, _DIAS))
        nova = conn.execute('INSERT INTO sid_conversas (user_email) VALUES (%s) RETURNING id', (user,)).fetchone()['id']
        conn.commit()
        return {'id': nova, 'user_email': user, 'mensagens': [], 'estado': {}, 'planilha': None, 'proposta': None}
    finally:
        conn.close()


def guardar(c, com_planilha=False):
    conn = get_connection()
    try:
        conn.execute('UPDATE sid_conversas SET mensagens=%s, estado=%s, proposta=%s, atualizada_em=NOW() WHERE id=%s AND user_email=%s',
                     (_json(c['mensagens']), _json(c['estado']), _json(c['proposta']) if c['proposta'] else None, c['id'], c['user_email']))
        if com_planilha:
            conn.execute('UPDATE sid_conversas SET planilha=%s WHERE id=%s AND user_email=%s',
                         (_json(c['planilha']), c['id'], c['user_email']))
        conn.commit()
    finally:
        conn.close()


def nota(c, texto):
    """O que aconteceu fora da conversa e o agente precisa de saber."""
    c['mensagens'].append({'role': 'user', 'content': f'[Nota do MyFinance] {texto}'})


def anotar(user, conversa_id, texto):
    if conversa_id:
        c = abrir(user, conversa_id)
        if c['id'] == str(conversa_id):
            nota(c, texto)
            guardar(c)


def apagar(user, conversa_id):
    conn = get_connection()
    try:
        conn.execute('DELETE FROM sid_conversas WHERE id=%s AND user_email=%s', (str(conversa_id), user))
        conn.commit()
    finally:
        conn.close()


def tirar_proposta(user, conversa_id, proposta_id):
    """A proposta que o usuário viu, uma só vez: dois cliques seguidos não gravam duas vezes."""
    conn = get_connection()
    try:
        r = conn.execute("""
            WITH antiga AS (SELECT id, proposta FROM sid_conversas WHERE id=%s AND user_email=%s AND proposta->>'id' = %s FOR UPDATE)
            UPDATE sid_conversas c SET proposta = NULL FROM antiga WHERE c.id = antiga.id RETURNING antiga.proposta
        """, (str(conversa_id), user, str(proposta_id))).fetchone()
        conn.commit()
        return r['proposta'] if r else None
    finally:
        conn.close()


# ── Gravar e desfazer ────────────────────────────────────────────────────────

def _linhas(conn, user, tabela, ids):
    return {r['id']: json.loads(_json(dict(r))) for r in conn.execute(
        f'SELECT * FROM {tabela} WHERE user_email=%s AND id = ANY(%s) FOR UPDATE', (user, list(ids))).fetchall()}


def _escrever(conn, user, tabela, linhas):
    """linhas: [{'id', ...colunas}]. Só entram colunas conhecidas, vindas do código e nunca do agente."""
    por_colunas = {}
    for t in linhas:
        por_colunas.setdefault(tuple(sorted(c for c in t if c != 'id')), []).append(t)
    for colunas, ts in por_colunas.items():
        if colunas:
            conn.execute(f'UPDATE {tabela} d SET {", ".join(f"{c} = n.{c}" for c in colunas)} '
                         f'FROM jsonb_populate_recordset(NULL::{tabela}, %s::jsonb) n WHERE d.id = n.id AND d.user_email = %s',
                         (_json(ts), user))


def _inserir(conn, user, tabela, linhas, com_id=False):
    ids = []
    for t in linhas:
        t = {k: v for k, v in t.items() if k != 'user_email' and (com_id or k != 'id')}
        cols = sorted(t)
        r = conn.execute(f'INSERT INTO {tabela} (user_email, {", ".join(cols)}) SELECT %s, {", ".join(f"n.{c}" for c in cols)} '
                         f'FROM jsonb_populate_record(NULL::{tabela}, %s::jsonb) n RETURNING id', (user, _json(t))).fetchone()
        ids.append(r['id'])
    return ids


def _igual(atual, esperado):
    return all(str(atual.get(c)) == str(v) or (atual.get(c) in (None, '') and v in (None, ''))
               or (isinstance(v, (int, float)) and isinstance(atual.get(c), (int, float)) and abs(atual[c] - v) < 1e-4 * max(1, abs(v)))
               for c, v in esperado.items())


def _posicoes_do_usuario(conn, user, tabela, linhas):
    if not tabela.endswith('_mensal') or tabela in ('despesas_mensal', 'receitas_mensal'):
        return
    ids = {t['posicao_id'] for t in linhas if t.get('posicao_id')}
    if ids - set(_linhas(conn, user, tabela.replace('_mensal', '_posicoes'), ids)):
        raise JaMudou('Uma das posições já não existe. Não gravei nada.')


def aplicar(user, proposta):
    """Grava tudo ou nada. Linhas que mudaram desde a proposta ficam como estão e são contadas."""
    conn = get_connection()
    try:
        feito, mudaram, receitas = [], 0, False
        for p in json.loads(_json(proposta['passos'])):
            tabela, tipo, linhas, atuais, novos = AREAS[p['area']].tabela, p['tipo'], p['linhas'], {}, {}
            if tipo == 'inserir':
                _posicoes_do_usuario(conn, user, tabela, [t['depois'] for t in linhas])
                ids = _inserir(conn, user, tabela, [t['depois'] for t in linhas])
                novos = _linhas(conn, user, tabela, ids)
                registo = [{'id': i, 'antes': None, 'depois': novos[i]} for i in ids]
            else:
                atuais = _linhas(conn, user, tabela, [t['id'] for t in linhas])
                vivas = [t for t in linhas if t['id'] in atuais and _igual(atuais[t['id']], t['antes'])]
                mudaram += len(linhas) - len(vivas)
                ids = [t['id'] for t in vivas]
                if tipo == 'alterar':
                    _posicoes_do_usuario(conn, user, tabela, [t['depois'] for t in vivas])
                    _escrever(conn, user, tabela, [{'id': t['id'], **t['depois']} for t in vivas])
                    novos = _linhas(conn, user, tabela, ids)
                    registo = [{'id': t['id'], 'antes': {c: atuais[t['id']][c] for c in t['depois']},
                                'depois': {c: novos[t['id']][c] for c in t['depois']}} for t in vivas]
                else:
                    filhos = AREAS[p['area']].filhos
                    # O banco apagaria os meses em cascata, sem ficar registo para desfazer.
                    if filhos and conn.execute(f'SELECT 1 FROM {filhos} WHERE posicao_id = ANY(%s) LIMIT 1', (ids,)).fetchone():
                        raise JaMudou('A evolução mensal destas posições mudou entretanto. Não apaguei nada. Peça de novo, por favor.')
                    conn.execute(f'DELETE FROM {tabela} WHERE user_email=%s AND id = ANY(%s)', (user, ids))
                    registo = [{'id': i, 'antes': atuais[i], 'depois': None} for i in ids]
            if registo:
                feito.append({'area': p['area'], 'tipo': tipo, 'linhas': registo})
                # As receitas de Despesas Mensais têm cópias noutra tela, que se atualizam lá.
                tocadas = [x for x in (*atuais.values(), *novos.values()) if x['id'] in set(ids)]
                receitas = receitas or (p['area'] == 'despesas' and any(x['receita'] for x in tocadas))
        op_id = None
        if feito:
            regras = db.aprender(conn, user, proposta.get('regras') or {})
            op_id = conn.execute('INSERT INTO sid_operacoes (user_email, passos, regras) VALUES (%s,%s,%s) RETURNING id',
                                 (user, _json(feito), _json(regras))).fetchone()['id']
        conn.commit()
        return {'id': op_id, 'receitas': receitas, 'mudaram': mudaram, 'passos': feito}
    finally:
        conn.close()   # sem commit, nada fica


def ultima(user):
    """A última operação do agente ainda por desfazer."""
    conn = get_connection()
    try:
        r = conn.execute('SELECT id, passos FROM sid_operacoes WHERE user_email=%s AND NOT desfeita ORDER BY id DESC LIMIT 1',
                         (user,)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def desfazer(user, op_id):
    """Repõe o que estava, menos as linhas mexidas entretanto. None se não houver nada para desfazer."""
    conn = get_connection()
    try:
        op = conn.execute('UPDATE sid_operacoes SET desfeita = TRUE WHERE id=%s AND user_email=%s AND NOT desfeita '
                          'RETURNING passos, regras', (op_id, user)).fetchone()
        if not op:
            return None
        repostas = mantidas = 0
        for p in reversed(op['passos']):
            tabela, linhas = AREAS[p['area']].tabela, p['linhas']
            atuais = _linhas(conn, user, tabela, [t['id'] for t in linhas])
            if p['tipo'] == 'apagar':
                vivas = [t for t in linhas if t['id'] not in atuais]
                _posicoes_do_usuario(conn, user, tabela, [t['antes'] for t in vivas])
                _inserir(conn, user, tabela, [t['antes'] for t in vivas], com_id=True)
            else:
                vivas = [t for t in linhas if t['id'] in atuais and _igual(atuais[t['id']], t['depois'])]
                if p['tipo'] == 'alterar':
                    _escrever(conn, user, tabela, [{'id': t['id'], **t['antes']} for t in vivas])
                else:
                    conn.execute(f'DELETE FROM {tabela} WHERE user_email=%s AND id = ANY(%s)', (user, [t['id'] for t in vivas]))
            repostas += len(vivas)
            mantidas += len(linhas) - len(vivas)
        db.esquecer(conn, user, op['regras'])
        conn.commit()
        return {'repostos': repostas, 'mantidos': mantidas, 'areas': sorted({p['area'] for p in op['passos']})}
    finally:
        conn.close()
