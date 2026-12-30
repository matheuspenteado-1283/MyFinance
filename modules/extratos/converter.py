"""Converte um extrato aberto para o formato do MyFinance, seguindo o que o agente indicou.

O agente diz onde está cada coisa. As datas, descrições e valores são copiados daqui, do arquivo original.
"""
import datetime
import re
import unicodedata
import uuid
from collections import Counter

import regex

from .categorizer import NAO_CATEGORIZADO
from .mascara import mascarar
from .moeda import detectar_em_texto, normalizar

_MESES = {m: i for i, nomes in enumerate((
    'jan ene', 'fev feb', 'mar', 'abr apr', 'mai may', 'jun', 'jul', 'ago aug', 'set sep', 'out oct', 'nov', 'dez dec dic'), 1)
    for m in nomes.split()}
_FORA_DO_MES = {'de', 'do', 'of', 't', 'z', 'as', 'seg', 'ter', 'qua', 'qui', 'sex', 'sab', 'dom', 'segunda', 'terca',
                'quarta', 'quinta', 'sexta', 'sabado', 'domingo', 'feira', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun',
                'th', 'st', 'nd', 'rd', 'h'}
_TRACOS = str.maketrans({c: '-' for c in '‐‑‒–—−'} | {'\xa0': ' ', '\u202f': ' '})
_DINHEIRO = re.compile(r'\d[\d.,]*[.,]\d\d(?!\d)')
_RESUMO = re.compile(r'(saldo|total|balance)')
_TEMPO = 0.1   # segundos por linha, para um padrão mal escrito não prender o servidor


def simples(texto):
    s = unicodedata.normalize('NFD', str(texto).lower())
    return ' '.join(''.join(c for c in s if unicodedata.category(c) != 'Mn').split())


# ── Datas e valores ──────────────────────────────────────────────────────────

def _partes_da_data(valor):
    """(números, mês por extenso) ou None quando o texto não é só uma data."""
    s = simples(str(valor).translate(_TRACOS))
    if not s or len(s) > 40:
        return None
    s = re.sub(r'[t ,]+\d{1,2}[:h]\d{2}.*$', '', s)
    mes = None
    for p in re.findall(r'[a-z]+', s):
        if p in _FORA_DO_MES:
            continue
        if p[:3] not in _MESES or mes:
            return None
        mes = _MESES[p[:3]]
    nums = re.findall(r'\d+', s)
    if len(nums) == 1 and len(nums[0]) == 8 and not mes:
        n = nums[0]
        nums = [n[:4], n[4:6], n[6:]] if n[:2] in ('19', '20') else [n[:2], n[2:4], n[4:]]
    return (nums, mes) if 1 <= len(nums) <= 3 and all(len(n) in (1, 2, 4) for n in nums) else None


def _data(valor, ordem, ano):
    if isinstance(valor, (datetime.datetime, datetime.date)):
        return valor.strftime('%Y-%m-%d')
    partes = _partes_da_data(valor) if isinstance(valor, str) else None
    if not partes:
        return None
    nums, mes = partes
    a = next((n for n in nums if len(n) == 4), None)
    curtos = [int(n) for n in nums if n != a or len(n) != 4]
    if mes:
        if not curtos:
            return None
        d = curtos[0]
        a = a or (curtos[1] if len(curtos) > 1 else None)
    else:
        if len(curtos) < 2:
            return None
        if len(nums) == 3 and len(nums[0]) == 4:
            mes, d = curtos
        elif ordem == 'amd' and len(curtos) == 3:
            a, mes, d = curtos
        else:
            (mes, d) = curtos[:2] if ordem == 'mda' else curtos[1::-1]
            a = a or (curtos[2] if len(curtos) > 2 else None)
    sem_ano = a is None
    a = int(a) if a is not None else ano
    if a < 100:
        a += 2000
    try:
        data = datetime.date(a, mes, d)
        if sem_ano and data > datetime.date.today() + datetime.timedelta(days=31):
            data = data.replace(year=a - 1)
    except ValueError:
        return None
    return data.isoformat()


def _ordem_real(valores, ordem):
    """A ordem dia/mês que as próprias datas provam, ou a que o agente indicou."""
    primeiro = segundo = False
    for v in valores:
        partes = _partes_da_data(v) if isinstance(v, str) else None
        if partes and not partes[1] and len(partes[0]) >= 2 and len(partes[0][0]) <= 2:
            primeiro |= int(partes[0][0]) > 12
            segundo |= int(partes[0][1]) > 12
    if primeiro != segundo and ordem != 'amd':
        return 'dma' if primeiro else 'mda'
    return ordem


def _numero(valor, decimal=','):
    """(valor absoluto, sinal escrito: -1, 1 ou 0). None quando a célula não tem um valor."""
    if isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return (abs(float(valor)), -1 if valor < 0 else 0) if valor == valor else None
    s = str(valor).translate(_TRACOS).strip()
    corpo = re.search(r'\d[\d.,\s\'’]*', s)
    if not corpo or len(s) > 40:
        return None
    n = re.sub(r'[\s\'’]', '', corpo.group()).rstrip('.,')
    fim = re.search(r'[.,](\d+)$', n)
    if fim and (len(fim.group(1)) != 3 or (n[fim.start()] == decimal and len(re.findall(r'[.,]', n)) == 1 and n.startswith('0'))):
        n = re.sub(r'[.,]', '', n[:fim.start()]) + '.' + fim.group(1)
    else:
        n = re.sub(r'[.,]', '', n)   # "1.500" são mil e quinhentos: dinheiro não tem três casas decimais
    antes, depois = s[:corpo.start()], simples(s[corpo.end():])
    if '-' in antes or depois.startswith('-') or ('(' in antes and ')' in s) or re.search(r'(?<![a-z])(d|db|dr|deb|debito)$', depois):
        sinal = -1
    else:
        sinal = 1 if '+' in antes or depois.startswith('+') or re.search(r'(?<![a-z])(c|cr|cred|credito)$', depois) else 0
    return float(n), sinal


def _sentido(texto):
    """-1 saída, 1 entrada, 0 não diz, numa célula de tipo (D/C, débito/crédito...)."""
    s = simples(texto)
    if s in ('-', 'd', 's') or re.match(r'(db|dr|deb|dbit|said|withdr|out|rc)', s):
        return -1
    if s in ('+', 'c', 'e') or re.match(r'(cr|entr|depos|in$|rd)', s):
        return 1
    return 0


# ── O que o agente indicou ───────────────────────────────────────────────────

_CAMPOS = ('data', 'valor', 'debito', 'credito', 'saldo', 'tipo', 'moeda')


class IndicacaoInvalida(ValueError):
    """O texto volta ao agente, para ele corrigir."""


def _inteiro(v, limite, nome):
    if v is None:
        return None
    if type(v) is not int or not 0 <= v < limite:
        raise IndicacaoInvalida(f'"{nome}" tem de ser um número entre 0 e {limite - 1}, ou null.')
    return v


def validar(ind, folhas):
    """Indicação do agente só com campos conhecidos e dentro do arquivo."""
    if not isinstance(ind, dict):
        raise IndicacaoInvalida('A resposta tem de ser um objeto JSON.')
    folha = _inteiro(ind.get('folha', 0), len(folhas), 'folha') or 0
    alvo = folhas[folha]
    n = len(alvo.linhas)
    cab = _inteiro(ind.get('cabecalho'), n, 'cabecalho')
    r = {'folha': folha, 'tipo_folha': alvo.tipo, 'cabecalho': cab,
         'primeira': _inteiro(ind.get('primeira'), n, 'primeira'),
         'ordem_data': ind.get('ordem_data') if ind.get('ordem_data') in ('dma', 'mda', 'amd') else 'dma',
         'decimal': ind.get('decimal') if ind.get('decimal') in (',', '.') else ',',
         'positivo': 'saida' if ind.get('positivo') == 'saida' else 'entrada',
         'ignorar': [simples(x) for x in ind.get('ignorar') or [] if isinstance(x, str) and len(x.strip()) >= 3][:10]}
    if r['primeira'] is None:
        r['primeira'] = 0 if cab is None else min(cab + 1, n - 1)
    if alvo.tipo == 'tabela':
        largura = len(alvo.linhas[0])
        cols = ind.get('colunas') if isinstance(ind.get('colunas'), dict) else {}
        r['colunas'] = {k: _inteiro(cols.get(k), largura, k) for k in _CAMPOS}
        desc = cols.get('descricao')
        desc = [desc] if type(desc) is int else desc if isinstance(desc, list) else []
        r['colunas']['descricao'] = [_inteiro(d, largura, 'descricao') for d in desc if d is not None][:4]
        tem = r['colunas']
        if tem['data'] is None or not tem['descricao'] or (tem['valor'] is None and tem['debito'] is None and tem['credito'] is None):
            raise IndicacaoInvalida('Faltam colunas: são precisas "data", "descricao" e "valor", ou "debito" e "credito".')
        return r
    grupos = set()
    for k in ('linha', 'linha_data'):
        p = ind.get(k)
        r[k] = None
        if not p:
            continue
        if not isinstance(p, str) or len(p) > 600:
            raise IndicacaoInvalida(f'"{k}" tem de ser uma expressão regular curta.')
        try:
            grupos |= set(regex.compile(p).groupindex)
        except regex.error as e:
            raise IndicacaoInvalida(f'"{k}" não é uma expressão regular válida: {e}.') from e
        r[k] = p
    if not r['linha'] or not {'data', 'descricao'} <= grupos or not grupos & {'valor', 'debito', 'credito'}:
        raise IndicacaoInvalida('Neste arquivo é preciso "linha", com os grupos data, descricao e valor.')
    tit = ind.get('titulos') if isinstance(ind.get('titulos'), dict) else {}
    r['titulos'] = {k: str(tit[k])[:40] for k in ('debito', 'credito', 'saldo') if tit.get(k)}
    return r


# ── Conversão ────────────────────────────────────────────────────────────────

def chave_da_linha(folha, i):
    """A forma da linha de títulos, para reconhecer o mesmo formato noutro arquivo."""
    linha = folha.linhas[i]
    partes = linha if folha.tipo == 'tabela' else [linha.texto]
    return f'{folha.tipo}|{len(partes)}|' + '|'.join(simples(mascarar(c)) for c in partes)


def _posicao(linha, inicio, fim):
    xs = [(a, b) for i, f, a, b in linha.marcas if i < fim and f > inicio]
    return (xs[0][0], xs[-1][1]) if xs else None


def _posicoes_dos_titulos(folha, ind):
    if ind['cabecalho'] is None:
        return {}
    linha = folha.linhas[ind['cabecalho']]
    texto, saida = simples(linha.texto), {}
    if len(texto) != len(linha.texto):
        texto = linha.texto.lower()
    for k, titulo in ind['titulos'].items():
        i = texto.find(simples(titulo))
        if i < 0:
            i = texto.find(titulo.lower())
        if i >= 0:
            saida[k] = _posicao(linha, i, i + len(titulo))
    return {k: v for k, v in saida.items() if v}


def _registros_da_tabela(folha, ind):
    c = ind['colunas']
    for i in range(ind['primeira'], len(folha.linhas)):
        linha = folha.linhas[i]
        r = {k: linha[c[k]] for k in _CAMPOS if c[k] is not None}
        r['descricao'] = ' '.join(str(linha[d]) for d in c['descricao'] if linha[d] != '')
        yield i, r


def _registros_do_texto(folha, ind):
    padrao = regex.compile(ind['linha'])
    do_dia = regex.compile(ind['linha_data']) if ind['linha_data'] else None
    titulos, data_atual = _posicoes_dos_titulos(folha, ind), None
    for i in range(ind['primeira'], len(folha.linhas)):
        linha = folha.linhas[i]
        texto = linha.texto.translate(_TRACOS)[:400]
        try:
            m = padrao.search(texto, timeout=_TEMPO)
            d = None if m or not do_dia else do_dia.search(texto, timeout=_TEMPO)
        except TimeoutError as e:
            raise IndicacaoInvalida('"linha" demora demais a correr. Use uma expressão mais simples, sem repetições encaixadas.') from e
        if d:
            data_atual = d.groupdict().get('data') or d.group()
            continue
        if not m:
            yield i, None
            continue
        r = {k: v for k, v in m.groupdict().items() if v is not None}
        r.setdefault('data', data_atual or '')
        if 'valor' in r and {'debito', 'credito'} <= set(titulos):
            x = _posicao(linha, *m.span('valor'))
            longe = {k: min(abs(x[1] - titulos[k][1]), abs(x[0] - titulos[k][0])) for k in ('debito', 'credito')}
            r[min(longe, key=longe.get)] = r.pop('valor')
        yield i, r


def _pelo_saldo(txns, soltos=()):
    """Quando o saldo de cada linha confirma os valores, é ele que diz o que entra e o que sai."""
    n = len(txns)
    if n < 3 or any(t['saldo'] is None for t in txns):
        return False
    for ordem in (1, -1):
        sinais = {}
        for k in range(1, n) if ordem == 1 else range(n - 1):
            dif = txns[k]['saldo'] - txns[k - ordem]['saldo']
            if abs(abs(dif) - txns[k]['valor_original']) < 0.011:
                sinais[k] = dif < 0
        if len(sinais) == n - 1:
            # A linha que falta não tem anterior: segue a mesma troca que as outras precisaram.
            falta = 0 if ordem == 1 else n - 1
            t = txns[falta]
            trocadas = sum(txns[k]['is_debit'] != s for k, s in sinais.items())
            # Um "saldo inicial" escrito no extrato resolve-a.
            antes = {round(abs(x), 2) for x in soltos}
            veio_de_mais = round(abs(t['saldo'] + t['valor_original']), 2) in antes
            veio_de_menos = round(abs(t['saldo'] - t['valor_original']), 2) in antes
            if veio_de_mais != veio_de_menos:
                sinais[falta] = veio_de_mais
            elif trocadas == n - 1 and not t['sentido']:
                sinais[falta] = not t['is_debit']
            for k, s in sinais.items():
                txns[k]['is_debit'] = s
                txns[k]['sentido'] = True
            return True
    return False


def _uma_folha(folha, ind, ano):
    registros = list(_registros_da_tabela(folha, ind) if folha.tipo == 'tabela' else _registros_do_texto(folha, ind))
    ordem = _ordem_real([r['data'] for _, r in registros if r], ind['ordem_data'])
    cab = ind['cabecalho']
    acima = folha.linhas[:ind['primeira']]
    if folha.tipo == 'tabela':
        usadas = [ind['colunas'][k] for k in ('valor', 'debito', 'credito') if ind['colunas'][k] is not None]
        titulos_valor = ' '.join(str(folha.linhas[cab][c]) for c in usadas) if cab is not None else ''
        topo = ' '.join(str(c) for linha in acima for c in linha if c != '')
    else:
        titulos_valor = ''
        topo = ' '.join(x.texto for x in (acima or folha.linhas[:10]))
    moeda_do_extrato = detectar_em_texto(titulos_valor) or detectar_em_texto(topo[:500]) or detectar_em_texto(topo)

    txns, perdidas = [], []
    for i, r in registros:
        if r is None:
            if _DINHEIRO.search(folha.linhas[i].texto) and not _RESUMO.match(simples(folha.linhas[i].texto)):
                perdidas.append(i)
            continue
        descricao = ' '.join(str(r['descricao']).translate(_TRACOS).split())
        s = simples(descricao)
        ignorada = any(s.startswith(p) for p in ind['ignorar'])
        deb, cred, val = (_numero(r[k], ind['decimal']) if k in r else None for k in ('debito', 'credito', 'valor'))
        sentido, valor, celula = False, None, None
        if deb and deb[0]:
            valor, is_debit, sentido, celula = deb[0], True, True, r['debito']
        elif cred and cred[0]:
            valor, is_debit, sentido, celula = cred[0], False, True, r['credito']
        elif val and val[0]:
            valor, celula = val[0], r['valor']
            tipo = _sentido(r['tipo']) if 'tipo' in r else 0
            if tipo:
                is_debit, sentido = tipo < 0, True
            else:
                is_debit = (val[1] < 0) == (ind['positivo'] == 'entrada')
                sentido = val[1] != 0
        if not valor or ignorada:
            continue
        data = _data(r['data'], ordem, ano)
        if not data or not descricao:
            if not _RESUMO.match(s):
                perdidas.append(i)
            continue
        saldo = _numero(r['saldo'], ind['decimal']) if 'saldo' in r else None
        moeda = (detectar_em_texto(celula) if isinstance(celula, str) else None) or normalizar(r.get('moeda')) or moeda_do_extrato
        txns.append({'data': data, 'descricao': descricao, 'valor_original': round(valor, 2), 'is_debit': is_debit,
                     'sentido': sentido, 'moeda': moeda, 'linha_idx': i,
                     'saldo': None if saldo is None else saldo[0] * (-1 if saldo[1] < 0 else 1)})
    usadas = {t['linha_idx'] for t in txns}
    fora = [x for i, x in enumerate(folha.linhas) if i not in usadas][:200]
    if folha.tipo == 'tabela':
        soltos = [n[0] for linha in fora for c in linha if c != '' and (n := _numero(c, ind['decimal']))]
    else:
        soltos = [n[0] for x in fora for v in _DINHEIRO.findall(x.texto) if (n := _numero(v, ind['decimal']))]
    if not _pelo_saldo(txns, soltos) and any(t['sentido'] for t in txns):
        for t in txns:
            t['sentido'] = True   # se uns trazem sinal, os que não trazem são o contrário
    return txns, perdidas


def _ano_do_extrato(folhas):
    anos = Counter()
    for f in folhas:
        for linha in f.linhas[:60]:
            texto = linha.texto if f.tipo == 'texto' else ' '.join(str(c) for c in linha)
            anos.update(re.findall(r'(?<!\d)20[1-4]\d(?!\d)', texto))
    hoje = datetime.date.today().year
    return max((int(a) for a in anos if int(a) <= hoje + 1), key=lambda a: (anos[str(a)], a), default=hoje)


def converter(folhas, ind):
    """(lançamentos, avisos para o usuário, linhas com valor que ficaram de fora [(folha, linha)])."""
    ano = _ano_do_extrato(folhas)
    principal = folhas[ind['folha']]
    txns, perdidas = _uma_folha(principal, ind, ano)
    perdidas = [(ind['folha'], i) for i in perdidas]
    vistos, por_ler = [Counter((t['data'], t['descricao'], t['valor_original'], t['is_debit']) for t in txns)], 0
    if ind['cabecalho'] is not None:
        chave = chave_da_linha(principal, ind['cabecalho'])
        salto = ind['primeira'] - ind['cabecalho']
        for f, outra in enumerate(folhas):
            if f == ind['folha']:
                continue
            i = next((i for i in range(min(len(outra.linhas), 40)) if outra.tipo == principal.tipo
                      and chave_da_linha(outra, i) == chave), None)
            if i is None:
                por_ler += len(outra.linhas) >= 3
                continue
            mais, fora = _uma_folha(outra, {**ind, 'cabecalho': i, 'primeira': i + salto}, ano)
            resumo = Counter((t['data'], t['descricao'], t['valor_original'], t['is_debit']) for t in mais)
            if mais and any(not resumo - v for v in vistos):
                continue   # a mesma folha outra vez
            vistos.append(resumo)
            txns += mais
            perdidas += [(f, i) for i in fora]
    avisos = []
    if perdidas:
        avisos.append(f'{len(perdidas)} linha{"s" if len(perdidas) > 1 else ""} com valores '
                      f'{"ficaram" if len(perdidas) > 1 else "ficou"} de fora, por não parecer{"em" if len(perdidas) > 1 else ""} lançamentos')
    if por_ler:
        avisos.append(f'o arquivo tem mais {por_ler} {"folhas ou tabelas" if por_ler > 1 else "folha ou tabela"} com outro formato, que não li')
    if txns and not any(t['sentido'] for t in txns):
        tipo = 'despesa' if txns[0]['is_debit'] else 'receita'
        avisos.append(f'o arquivo não diz o que entra e o que sai: tratei tudo como {tipo}')
    elif duvidas := [t for t in txns if not t['sentido']]:
        avisos.append('o arquivo não diz se ' + ', '.join(f'“{t["descricao"][:40]}”' for t in duvidas[:3])
                      + f' {"entrou ou saiu" if len(duvidas) == 1 else "entraram ou saíram"}: confira')
    return _acabar(txns), avisos, perdidas


def _acabar(txns):
    for n, t in enumerate(txns):
        del t['sentido']
        metade = round(t['valor_original'] / 2, 2)
        t.update(id=str(uuid.uuid4())[:8], cambio=None, valor_eur=None, pag1=metade, pag2=metade, categoria=NAO_CATEGORIZADO,
                 receita=not t['is_debit'], data_fallback=False, linha_idx=n)
    return txns


def da_transcricao(paginas):
    """(lançamentos, avisos) do que o agente transcreveu de imagens. Aqui os números vieram da IA."""
    txns, recusadas = [], 0
    ano = datetime.date.today().year
    for p in paginas:
        linhas = p.get('lancamentos') if isinstance(p.get('lancamentos'), list) else []
        for r in linhas:
            r = r if isinstance(r, dict) else {}
            texto = str(r.get('data') or '').strip()
            if re.fullmatch(r'\d{1,2}-\d{1,2}', texto):
                data = _data(texto, 'mda', ano)
            else:
                data = _data(texto, 'dma', ano)
            valor, descricao = _numero(r.get('valor') if r.get('valor') is not None else '', '.'), ' '.join(str(r.get('descricao') or '').split())
            if not data or not descricao or not valor or not valor[0]:
                recusadas += 1
                continue
            saldo = _numero(r['saldo'], '.') if r.get('saldo') is not None else None
            txns.append({'data': data, 'descricao': descricao[:300], 'valor_original': round(valor[0], 2), 'is_debit': valor[1] < 0,
                         'sentido': True, 'moeda': normalizar(p.get('moeda')), 'linha_idx': 0,
                         'saldo': None if saldo is None else saldo[0] * (-1 if saldo[1] < 0 else 1)})
    avisos = []
    if len(txns) >= 3 and all(t['saldo'] is not None for t in txns):
        if _pelo_saldo(txns):
            avisos.append('os valores batem com o saldo de cada linha')
        else:
            avisos.append('alguns valores não batem com o saldo da linha: compare com o extrato antes de gravar')
    else:
        avisos.append('os números foram lidos de uma imagem: compare com o extrato antes de gravar')
    if recusadas:
        avisos.append(f'{recusadas} linha{"s" if recusadas > 1 else ""} da imagem sem data ou valor legível {"ficaram" if recusadas > 1 else "ficou"} de fora')
    return _acabar(txns), avisos
