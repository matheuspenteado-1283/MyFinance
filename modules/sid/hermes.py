"""Ligação ao agente Hermes na VPS (API compatível com OpenAI).

A conversa da SID está em agente.py e a leitura de extratos em modules/extratos/agente.py. Ambas usam daqui
`configurado`, `perguntar` e `motivo`.

Ambiente: HERMES_URL, HERMES_API_KEY e, se for preciso, HERMES_MODEL.
"""
import logging
import os
import time

import requests

logger = logging.getLogger(__name__)


class HermesIndisponivel(Exception):
    """O texto diz ao usuário, sem dados internos, porque não houve resposta."""


class ErroDoModelo(Exception):
    """O Hermes está de pé, mas o modelo de IA do perfil recusou ou falhou."""


def configurado():
    return bool(os.getenv('HERMES_URL') and os.getenv('HERMES_API_KEY'))


def motivo(erro, tempo=None):
    if isinstance(erro, requests.Timeout):
        return 'ele demorou demais' + (f' (mais de {tempo} segundos)' if tempo else '')
    if isinstance(erro, requests.HTTPError) and erro.response is not None:
        return f'ele recusou o pedido (código {erro.response.status_code})'
    if isinstance(erro, requests.ConnectionError):
        return 'não consegui ligar a ele'
    if isinstance(erro, ErroDoModelo):
        return 'o modelo de IA dele deu erro'
    return 'não percebi a resposta dele'


def perguntar(mensagens, limite):
    r = requests.post(
        os.environ['HERMES_URL'].rstrip('/') + '/v1/chat/completions',
        headers={'Authorization': f'Bearer {os.environ["HERMES_API_KEY"]}'},
        json={'model': os.getenv('HERMES_MODEL', 'hermes-agent'), 'stream': False, 'messages': mensagens},
        timeout=max(limite - time.monotonic(), 1))
    r.raise_for_status()
    dados = r.json()
    escolha = dados['choices'][0]
    if escolha.get('finish_reason') == 'error':
        # O Hermes manda 200, com o erro do modelo no lugar da resposta.
        logger.warning('[sid] o modelo do Hermes falhou: %s', str((dados.get('hermes') or {}).get('error') or '')[:200])
        raise ErroDoModelo
    return str(escolha['message']['content'] or '')
