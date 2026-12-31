"""Ligação ao agente Hermes na VPS (API compatível com OpenAI).

A conversa da SID está em agente.py e a leitura de extratos em modules/extratos/agente.py. Ambas usam daqui
`configurado`, `perguntar` e `motivo`.

Ambiente: HERMES_URL, HERMES_API_KEY e, se for preciso, HERMES_MODEL.
"""
import os
import time

import requests


class HermesIndisponivel(Exception):
    """O texto diz ao usuário, sem dados internos, porque não houve resposta."""


def configurado():
    return bool(os.getenv('HERMES_URL') and os.getenv('HERMES_API_KEY'))


def motivo(erro, tempo=None):
    if isinstance(erro, requests.Timeout):
        return 'ele demorou demais' + (f' (mais de {tempo} segundos)' if tempo else '')
    if isinstance(erro, requests.HTTPError) and erro.response is not None:
        return f'ele recusou o pedido (código {erro.response.status_code})'
    if isinstance(erro, requests.ConnectionError):
        return 'não consegui ligar a ele'
    return 'não percebi a resposta dele'


def perguntar(mensagens, limite):
    r = requests.post(
        os.environ['HERMES_URL'].rstrip('/') + '/v1/chat/completions',
        headers={'Authorization': f'Bearer {os.environ["HERMES_API_KEY"]}'},
        json={'model': os.getenv('HERMES_MODEL', 'hermes-agent'), 'stream': False, 'messages': mensagens},
        timeout=max(limite - time.monotonic(), 1))
    r.raise_for_status()
    return str(r.json()['choices'][0]['message']['content'] or '')
