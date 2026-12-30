"""Ligação ao agente Hermes na VPS (API compatível com OpenAI).

No chat, o Hermes só traduz a frase do usuário numa operação. Quem consulta, escolhe os lançamentos, altera e
grava é o MyFinance. Sai do app a frase, sem e-mails, IBAN, números longos ou nomes registados, e a lista de
categorias. Nunca saem lançamentos, contas ou o usuário. A leitura de extratos, com outras regras, está em
modules/extratos/agente.py e usa daqui `configurado`, `perguntar` e `motivo`.

Ambiente: HERMES_URL, HERMES_API_KEY e, se for preciso, HERMES_MODEL.
"""
import json
import logging
import os
import re
import time

import requests

logger = logging.getLogger(__name__)

_TIMEOUT = 45
_INSTRUCOES = '''Você é a SID, a agente do MyFinance que consulta, corrige e lança despesas e receitas.
Você não executa nada nem precisa dos dados: traduz o pedido numa única operação, e o MyFinance consulta o banco,
executa e responde ao usuário. Responda sempre e só com JSON, sem texto à volta, mesmo quando for uma pergunta:
{"acao": "consultar" | "lancar" | "alterar" | "excluir" | "confirmar_sugestoes" | "gravar" | "desfazer" | "conversa",
 "filtro": {"texto": "parte da descrição", "categoria": "", "moeda": "BRL", "mes": "AAAA-MM", "ano": "AAAA",
            "de": "AAAA-MM-DD", "ate": "AAAA-MM-DD", "gravado_de": "AAAA-MM-DD", "gravado_ate": "AAAA-MM-DD",
            "tipo": "receita" | "despesa", "valor_min": 0, "valor_max": 0,
            "sem_categoria": true, "sem_moeda": true, "entradas": true, "todos": true},
 "mudar": {"categoria": "", "moeda": "EUR", "mes": "AAAA-MM", "receita": true, "divisao": 50,
           "comentario": "texto a escrever nos comentários"},
 "area": "lancamentos" | "planejamento" | "investimentos" | "reservas" | "trader" | "impostos" | "aliquotas" |
         "emprestimos" | "saldo" | "patrimonio" | "contas" | "categorias",
 "medida": "lista" | "total" | "quantidade" | "maiores", "por": "categoria" | "mes" | "conta" | "moeda",
 "lancamento": {"descricao": "", "valor": 25.5, "moeda": "EUR", "data": "AAAA-MM-DD", "categoria": "",
                "receita": false, "comentario": ""},
 "resposta": "só na acao conversa"}
Exemplos: "quanto foi o supermercado em novembro?" →
{"acao": "consultar", "filtro": {"texto": "supermercado", "mes": "2026-11", "tipo": "despesa"}, "medida": "total"}
"anota aí que o táxi ficou em 12 euros" →
{"acao": "lancar", "lancamento": {"descricao": "Táxi", "valor": 12, "moeda": "EUR"}}
"será que ainda tenho folga no orçamento do supermercado?" →
{"acao": "consultar", "area": "planejamento", "filtro": {"texto": "supermercado"}}
"area" é só de consultar e diz que parte do app responde; sem ela, são as despesas e receitas lançadas. Nas outras
áreas, "texto" é o nome procurado (banco, ativo, pessoa, imposto ou categoria) e "por" também pode ser "tipo" ou "ativo".
Criar ou alterar dados das outras áreas ainda não: use "conversa" e diga que se faz na tela respetiva.
Hoje é %s. "medida" e "por" são só de consultar e "lancamento" só de lancar. "de" e "ate" são a data da despesa;
"gravado_de" e "gravado_ate", o dia em que entrou no app. Em lancar, indique a moeda só se o pedido a disser.
Inclua apenas os campos que o pedido menciona. "divisao" é a percentagem do primeiro pagador.
Copie "comentario" letra por letra do pedido. "todos" serve quando o pedido vale para tudo.
Descrição, data e valor de um lançamento não se alteram: use "conversa" e diga que se faz em Despesas Mensais.
Criar categorias ou contas também não: use "conversa" e diga que se faz em Cadastros.
Use somente categorias desta lista, escritas exatamente assim: %s.
Se o pedido não disser quais lançamentos ou o que mudar, use a acao "conversa" e pergunte em português,
numa frase curta. Você não vê os lançamentos: nunca invente valores nem afirme que alterou algo.'''


class HermesIndisponivel(Exception):
    """O texto diz ao usuário, sem dados internos, porque não houve resposta."""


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


def motivo(erro, tempo=_TIMEOUT):
    if isinstance(erro, requests.Timeout):
        return f'ele demorou demais (mais de {tempo} segundos)'
    if isinstance(erro, requests.HTTPError) and erro.response is not None:
        return f'ele recusou o pedido (código {erro.response.status_code})'
    if isinstance(erro, requests.ConnectionError):
        return 'não consegui ligar a ele'
    return 'não percebi a resposta dele'


def _ler_operacao(texto):
    """O primeiro objeto JSON com uma ação, haja o que houver à volta."""
    for m in re.finditer(r'\{', texto):
        try:
            op = json.JSONDecoder().raw_decode(texto, m.start())[0]
        except ValueError:
            continue
        if 'acao' in op:
            return op
    raise ValueError('sem operação')


_SO_JSON = 'Responda ao pedido anterior só com o JSON da operação, sem mais nenhuma palavra.'


def perguntar(mensagens, limite):
    r = requests.post(
        os.environ['HERMES_URL'].rstrip('/') + '/v1/chat/completions',
        headers={'Authorization': f'Bearer {os.environ["HERMES_API_KEY"]}'},
        json={'model': os.getenv('HERMES_MODEL', 'hermes-agent'), 'stream': False, 'messages': mensagens},
        timeout=max(limite - time.monotonic(), 1))
    r.raise_for_status()
    return str(r.json()['choices'][0]['message']['content'])


def pedir_operacao(mensagem, ctx, hoje):
    """Operação proposta pelo agente, ainda por validar."""
    nomes = sorted({p for n in ctx['nomes'] for p in re.findall(r'\w{3,}', n)}, key=len, reverse=True)
    # Uma categoria com o nome de alguém segue com um rótulo neutro.
    rotulos = {}
    for i, c in enumerate(dict.fromkeys(ctx['despesas'] + ctx['receitas']), 1):
        rotulo = f'Categoria {i}' if _tem_nome(c, nomes) else c
        rotulos[rotulo] = c
        if rotulo != c:
            mensagem = re.sub(re.escape(c), rotulo, mensagem, flags=re.I)
    limpa = limpar(mensagem, nomes)
    mensagens = [
        {'role': 'system', 'content': _INSTRUCOES % (hoje.isoformat(), json.dumps(list(rotulos), ensure_ascii=False))},
        {'role': 'user', 'content': limpa}]
    limite = time.monotonic() + _TIMEOUT
    try:
        texto = perguntar(mensagens, limite)
        try:
            op = _ler_operacao(texto)
        except ValueError:
            # Respondeu a conversar. Pede-se uma vez o formato certo, dentro do mesmo tempo.
            logger.info('[sid] Hermes respondeu sem JSON: %.120r', texto)
            mensagens += [{'role': 'assistant', 'content': texto[:1000]}, {'role': 'user', 'content': _SO_JSON}]
            op = _ler_operacao(perguntar(mensagens, limite))
    except Exception as e:
        logger.warning('[sid] Hermes sem resposta válida: %s, %s', type(e).__name__, motivo(e))
        raise HermesIndisponivel(motivo(e)) from e
    for parte in ('filtro', 'mudar', 'lancamento'):
        if isinstance(op.get(parte), dict) and op[parte].get('categoria') in rotulos:
            op[parte]['categoria'] = rotulos[op[parte]['categoria']]
    comentario = isinstance(op.get('mudar'), dict) and op['mudar'].get('comentario')
    if comentario and (limpa != ' '.join(mensagem.split()) or str(comentario).lower() not in limpa.lower()):
        # A frase saiu sem nomes ou números: o comentário voltaria incompleto ou inventado.
        return {'acao': 'conversa', 'resposta': 'Para não errar o comentário, escreva-o entre aspas, assim: '
                                                'coloca "o seu texto" nos comentários.'}
    if op.get('acao') == 'lancar' and limpa != ' '.join(mensagem.split()):
        # O mesmo cuidado com a descrição de um lançamento novo.
        return {'acao': 'conversa', 'resposta': 'Para não errar a descrição, escreva assim: '
                                                'lança 25 euros de almoço com a Maria em 05/12/2026.'}
    return op
