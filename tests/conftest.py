"""Testes com PostgreSQL local descartável.

    TEST_DATABASE_URL=postgresql://postgres@localhost:5455/mftest python -m pytest tests

As tabelas são esvaziadas a cada teste: só é aceite um banco em localhost cujo nome contenha "test".
"""
import os
import sys
import urllib.parse

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TEST_URL = os.getenv('TEST_DATABASE_URL', '')


def _parametros_de_teste():
    u = urllib.parse.urlparse(TEST_URL)
    if u.hostname not in ('localhost', '127.0.0.1') or 'test' not in u.path:
        pytest.exit('TEST_DATABASE_URL tem de apontar para um banco de testes em localhost.')
    return {'host': u.hostname, 'port': u.port or 5432, 'dbname': u.path.lstrip('/'),
            'user': u.username, 'password': u.password or '', 'connect_timeout': 5}


@pytest.fixture(scope='session')
def app(tmp_path_factory):
    if not TEST_URL:
        pytest.skip('TEST_DATABASE_URL não definida')
    params = _parametros_de_teste()
    import db.connection as conexao
    # Ignora o DATABASE_URL do ambiente: o teste nunca pode chegar ao banco real.
    conexao._parse_db_url = lambda _url: dict(params)
    os.environ['DATABASE_URL'] = TEST_URL
    from app import create_app
    app = create_app()
    app.config['TESTING'] = True
    app.config['UPLOAD_FOLDER'] = str(tmp_path_factory.mktemp('uploads'))
    return app


class Banco:
    def exec(self, sql, params=None):
        from db.connection import get_connection
        conn = get_connection()
        conn.execute(sql, params)
        conn.commit()
        conn.close()

    def todos(self, sql, params=None):
        from db.connection import get_connection
        conn = get_connection()
        linhas = [dict(r) for r in conn.execute(sql, params).fetchall()]
        conn.close()
        return linhas

    def valor(self, sql, params=None):
        return list(self.todos(sql, params)[0].values())[0]

    def despesa(self, email, descricao='CONTINENTE', categoria='Mercado', valor=100.0, moeda='EUR',
                usr1='100', usr2='0', receita=0, mes='2026-12', data='2026-12-03', valor_eur=None):
        self.exec('''INSERT INTO despesas_mensais (user_email, data, descricao, valor_original, moeda,
                     usr1, usr2, categoria_final, receita, mes_referencia, valor_eur)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                  (email, data, descricao, valor, moeda, usr1, usr2, categoria, receita, mes, valor_eur))

    def categorias(self, email, *nomes, tabela='cad_despesas', coluna='despesa'):
        for n in nomes:
            self.exec(f'INSERT INTO {tabela} (user_email, {coluna}) VALUES (%s,%s)', (email, n))


@pytest.fixture
def db(app):
    banco = Banco()
    tabelas = [t['tablename'] for t in
               banco.todos("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
    banco.exec('TRUNCATE ' + ', '.join(tabelas) + ' RESTART IDENTITY CASCADE')
    return banco


@pytest.fixture
def cliente(app, db):
    def entrar(email):
        c = app.test_client()
        with c.session_transaction() as s:
            s['user_email'] = email
        return c
    return entrar


@pytest.fixture(autouse=True)
def sem_rede(monkeypatch):
    """Nenhum teste chama o serviço de cotação real."""
    import exchange_api
    import requests

    def bloqueado(*_a, **_k):
        raise requests.ConnectionError('rede bloqueada nos testes')

    monkeypatch.setattr(exchange_api.requests, 'get', bloqueado)
    exchange_api._rate_cache.clear()
    if hasattr(exchange_api, 'limpar_estado'):
        exchange_api.limpar_estado()
