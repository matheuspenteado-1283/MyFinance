"""O que o agente vê de um extrato: a forma, nunca o conteúdo.

Cada letra vira X e cada algarismo vira 9. Só passam em claro as palavras desta lista fechada, que são
termos de extrato, meses e moedas. Um nome, um valor ou um número de conta não consegue sair.
"""
import re
import unicodedata

_VOCABULARIO = set('''
    data dat dia mes ano hora periodo date day month year time posted booking booked completed started
    movimento movimentos mov movim operacao oper transacao transacoes lancamento lancamentos registro transaction
    transactions processamento contabilistico contabil liquidacao vencimento emissao fecha
    descricao descritivo historico detalhe detalhes referencia ref designacao memo payee details description narrative
    merchant estabelecimento title concepto concept reference observacoes notas info
    valor valores montante quantia importancia importe total amount value sum debito debitos deb credito creditos cred
    debit credit dbit crdt cdt dbt ind entrada entradas saida saidas retirado recebido pago gasto withdrawal deposit
    paid out in saldo saldos balance disponivel cativo controlo inicial final anterior atual actual running
    tipo type natureza sinal categoria category moeda divisa currency ccy curdef cambio taxa rate original
    conta account agencia balcao banco bank extrato statement fatura invoice cartao card limite limit codigo cod
    documento doc numero number id fitid trntype trnamt dtposted dtuser name checknum bookg val dt amt ntry dtls tx
    rmt inf ustrd addtl
    jan fev mar abr mai jun jul ago set out nov dez janeiro fevereiro marco abril maio junho julho agosto setembro
    outubro novembro dezembro feb apr may aug sep oct dec january february march april june july august september
    october november december ene dic enero febrero mayo junio julio septiembre octubre noviembre diciembre
    seg ter qua qui sex sab dom de do da dos das em e a of to from ate
    eur usd brl gbp chf euro euros real reais dolar dolares r us d c db cr dr
'''.split())


def _normal(palavra):
    s = unicodedata.normalize('NFD', palavra.lower())
    return ''.join(c for c in s if unicodedata.category(c) != 'Mn')


def _palavra(m):
    return m.group() if _normal(m.group()) in _VOCABULARIO else 'X' * len(m.group())


def mascarar(valor):
    texto = re.sub(r'\d', '9', unicodedata.normalize('NFC', str(valor)))
    # Só a pontuação corrente sobrevive tal e qual; o resto que não é letra vira ponto de interrogação.
    texto = re.sub(r'[^\W\d_]+', _palavra, texto)
    return re.sub(r'[^\w\s.,;:/\\()\[\]{}<>+*=%#@!?&$€£|"\'’`´^~°ºª\-‐‑‒–—−]', '?', texto)
