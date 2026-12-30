"""Ligação ao agente Hermes na VPS (API compatível com OpenAI).

O Hermes só traduz a frase do usuário numa operação. Quem escolhe os lançamentos, altera e grava é o
MyFinance. Sai do app a frase, sem e-mails, IBAN, números longos ou nomes registados, e a lista de
categorias. Nunca saem lançamentos, valores do extrato, contas ou o usuário.

Ambiente: HERMES_URL, HERMES_API_KEY e, se for preciso, HERMES_MODEL.
"""
import json
import logging
import os
import re

import requests

logger = logging.getLogger(__name__)

_TIMEOUT = 45
_INSTRUCOES = '''Você é a SID, a agente do MyFinance que corrige lançamentos financeiros em massa.
Traduza o pedido do usuário numa única operação e responda só com JSON, sem texto à volta:
{"acao": "alterar" | "excluir" | "confirmar_sugestoes" | "gravar" | "desfazer" | "conversa",
 "filtro": {"texto": "parte da descrição", "categoria": "", "moeda": "BRL", "mes": "AAAA-MM",
            "tipo": "receita" | "despesa", "valor_min": 0, "valor_max": 0,
            "sem_categoria": true, "sem_moeda": true, "entradas": true, "todos": true},
 "mudar": {"categoria": "", "moeda": "EUR", "mes": "AAAA-MM", "receita": true, "divisao": 50},
 "resposta": "só na acao conversa"}
Inclua apenas os campos que o pedido menciona. "divisao" é a percentagem do primeiro pagador.
Use somente categorias desta lista, escritas exatamente assim: %s.
Se o pedido não disser quais lançamentos ou o que mudar, use a acao "conversa" e pergunte em português,
numa frase curta. Você não vê os lançamentos: nunca invente valores nem afirme que alterou algo.'''


class HermesIndisponivel(Exception):
    pass


def configurado():
    return bool(os.getenv('HERMES_URL') and os.getenv('HERMES_API_KEY'))


def _tem_nome(texto, nomes):
    return any(re.search(rf'(?<!\w){re.escape(n)}(?!\w)', texto, re.I) for n in nomes)


def limpar(texto, nomes=()):
    """Retira da frase o que identifica pessoas ou contas."""
    s = re.sub(r'\S+@\S+', ' ', str(texto))
    s = re.sub(r'\b[A-Za-z]{2}\d{2}(?: ?[A-Za-z0-9]{4}){3,}(?: ?[A-Za-z0-9]{1,4})?\b', ' ', s)
    s = re.sub(r'(?<!\d)\d(?:[ .\-/]?\d){6,}(?!\d)', ' ', s)
    for nome in nomes:
        s = re.sub(rf'(?<!\w){re.escape(nome)}(?!\w)', ' ', s, flags=re.I)
    return ' '.join(s.split())[:500]


def pedir_operacao(mensagem, ctx):
    """Operação proposta pelo agente, ainda por validar."""
    nomes = sorted({p for n in ctx['nomes'] for p in re.findall(r'\w{3,}', n)}, key=len, reverse=True)
    # Uma categoria com o nome de alguém segue com um rótulo neutro.
    rotulos = {}
    for i, c in enumerate(dict.fromkeys(ctx['despesas'] + ctx['receitas']), 1):
        rotulo = f'Categoria {i}' if _tem_nome(c, nomes) else c
        rotulos[rotulo] = c
        if rotulo != c:
            mensagem = re.sub(re.escape(c), rotulo, mensagem, flags=re.I)
    try:
        r = requests.post(
            os.environ['HERMES_URL'].rstrip('/') + '/v1/chat/completions',
            headers={'Authorization': f'Bearer {os.environ["HERMES_API_KEY"]}'},
            json={'model': os.getenv('HERMES_MODEL', 'hermes-agent'), 'stream': False, 'messages': [
                {'role': 'system', 'content': _INSTRUCOES % json.dumps(list(rotulos), ensure_ascii=False)},
                {'role': 'user', 'content': limpar(mensagem, nomes)}]},
            timeout=_TIMEOUT)
        r.raise_for_status()
        texto = r.json()['choices'][0]['message']['content']
        op = json.JSONDecoder().raw_decode(texto[texto.index('{'):])[0]
    except Exception as e:
        logger.warning('[sid] Hermes sem resposta válida: %s', type(e).__name__)
        raise HermesIndisponivel() from e
    for parte in ('filtro', 'mudar'):
        if isinstance(op.get(parte), dict) and op[parte].get('categoria') in rotulos:
            op[parte]['categoria'] = rotulos[op[parte]['categoria']]
    return op
