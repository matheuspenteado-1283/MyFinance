"""Sobe o app com dados de exemplo e cotação fixa, para o teste no navegador (revisao.js).

    TEST_DATABASE_URL=postgresql://postgres@localhost:5455/mftest python tests/e2e/servidor.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import conftest  # noqa: E402  (acrescenta a raiz do projeto ao path)

A = 'a@t.pt'
params = conftest._parametros_de_teste()
import db.connection as conexao  # noqa: E402
conexao._parse_db_url = lambda _url: dict(params)
os.environ['DATABASE_URL'] = conftest.TEST_URL

import exchange_api  # noqa: E402


class Resposta:
    status_code = 200

    def __init__(self, url, params=None):
        self.url, self.params = url, params

    def raise_for_status(self):
        pass

    def json(self):
        return {'rates': {'EUR': 0.16, 'BRL': 6.25}}


exchange_api.requests.get = lambda url, params=None, **_k: Resposta(url, params)

from app import create_app  # noqa: E402
from flask import session  # noqa: E402

# Agente de mentira na leitura de extratos. Nada sai para a rede.
import json  # noqa: E402
from amostras import agente_ideal  # noqa: E402
from modules.extratos import agente  # noqa: E402

_LIDO = {'moeda': 'EUR', 'lancamentos': [{'data': '2026-11-12', 'descricao': 'TALHO DA FOTO', 'valor': -18.3, 'saldo': None}]}


def _responder(mensagens, _limite):
    conteudo = mensagens[1]['content']
    return json.dumps(_LIDO if isinstance(conteudo, list) else agente_ideal(json.loads(conteudo)))


agente._perguntar = _responder

app = create_app()
app.config['UPLOAD_FOLDER'] = tempfile.mkdtemp()

banco = conftest.Banco()
tabelas = [t['tablename'] for t in banco.todos("SELECT tablename FROM pg_tables WHERE schemaname='public'")]
banco.exec('TRUNCATE ' + ', '.join(tabelas) + ' RESTART IDENTITY CASCADE')
banco.categorias(A, 'Alimentação', 'Lazer', 'Mercado', 'Saúde', 'Transporte')
banco.exec("INSERT INTO cad_contas (user_email, descricao) VALUES (%s, 'Banco Novo')", (A,))
banco.despesa(A, 'DROGASIL', 'Saúde', moeda='BRL', valor_eur=16, mes='2026-11', data='2026-11-03')
banco.despesa(A, 'CONTINENTE PALMELA 1123', 'Mercado', valor_eur=100, mes='2026-11', data='2026-11-04')
banco.despesa(A, 'SEM COTACAO', 'Lazer', moeda='BRL', valor_eur=None, mes='2026-11', data='2026-11-05')

banco.exec("INSERT INTO investimentos_posicoes (user_email, tp_investimento, banco, moeda, valor_investido_inicial) "
           "VALUES (%s,'CDB','Banco Novo','BRL',1000), (%s,'ETF','Corretora','EUR',500)", (A, A))
banco.exec("INSERT INTO budget_items (user_email, ano, tipo, categoria_nome, valor_nov) "
           "VALUES (%s,2026,'despesa','Mercado',400), (%s,2026,'despesa','Saúde',5)", (A, A))


@app.route('/_entrar')
def _entrar():
    session['user_email'] = A
    return 'ok'


if __name__ == '__main__':
    app.run(port=int(os.getenv('PORT', '5066')))
