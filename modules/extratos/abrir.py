"""Abre um arquivo de extrato e devolve o que está lá dentro, sem o interpretar.

O tipo é reconhecido pelo conteúdo, não pela extensão. Saber qual coluna é a data ou o valor é com
o agente (agente.py); aqui só se chega às células e às linhas de texto.
"""
import csv
import datetime
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from dataclasses import dataclass, field

from .errors import (ArquivoComSenha, ArquivoIlegivel, ArquivoImagem, ArquivoVazio, FormatoNaoSuportado)

_MAX_ABERTO = 64 * 1024 * 1024
_MAX_LINHAS = 20000
_MAX_PAGINAS_IMAGEM = 10
_LADO = 1800   # pixels: chega para ler letra pequena sem pesar no envio
_MAX_JPEG = 700 * 1024
_IMAGENS = (b'\xff\xd8\xff', b'\x89PNG', b'GIF8', b'II*\x00', b'MM\x00*', b'BM')


@dataclass
class Linha:
    """Linha de texto. `marcas` diz onde cada palavra está na página: (início, fim, x0, x1)."""
    texto: str
    marcas: list = field(default_factory=list)


@dataclass
class Folha:
    # 'tabela' (linhas são listas de células), 'texto' (são Linha) ou 'imagem' (são JPEG, um por página)
    tipo: str
    linhas: list


def _nome(el):
    return str(el.tag).rsplit('}', 1)[-1]


def _attr(el, nome):
    return next((v for k, v in el.attrib.items() if k.rsplit('}', 1)[-1] == nome), None)


def _tabela(linhas):
    limpas = []
    for linha in linhas[:_MAX_LINHAS]:
        linha = ['' if c is None or c != c else c.strip() if isinstance(c, str) else c for c in linha]
        while linha and linha[-1] == '':
            linha.pop()
        limpas.append(linha)
    largura = max(map(len, limpas), default=0)
    return Folha('tabela', [x + [''] * (largura - len(x)) for x in limpas if x])


def _linha_de_palavras(palavras, folga):
    """Junta palavras (x0, x1, texto): um espaço dentro da mesma célula, três entre células."""
    texto, marcas, fim = '', [], None
    for x0, x1, t in palavras:
        if texto:
            texto += '   ' if x0 - fim > folga else ' '
        marcas.append((len(texto), len(texto) + len(t), x0, x1))
        texto += t
        fim = x1
    return Linha(texto, marcas)


def _texto_corrido(texto):
    linhas = []
    for bruta in texto.splitlines()[:_MAX_LINHAS]:
        palavras = [(m.start(), m.end(), m.group()) for m in re.finditer(r'\S+', bruta)]
        if palavras:
            linhas.append(_linha_de_palavras(palavras, 1))
    return Folha('texto', linhas)


# ── Texto ────────────────────────────────────────────────────────────────────

def _decodificar(dados):
    if dados[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return dados.decode('utf-16', 'replace')
    try:
        return dados.decode('utf-8-sig')
    except UnicodeDecodeError:
        return dados.decode('cp1252', 'replace')


def _delimitado(texto):
    """As células de um CSV, com o separador que dá a tabela mais cheia. None se não for uma."""
    linhas = [x for x in texto.splitlines() if x.strip()][:200]
    melhor, nota = None, 0
    for sep in ';\t|,':
        uteis = linhas
        if sep == ',':
            # Em "25,40   974,60" a vírgula é decimal, não separa colunas.
            uteis = [x for x in linhas if len(re.findall(r',(?!\d\d(?!\d))|(?<!\d),|,(?=\d{4}-)', x)) >= 2]
        larguras = Counter(len(r) for r in csv.reader(uteis, delimiter=sep) if len(r) >= 3)
        if not larguras:
            continue
        largura, vezes = max(larguras.items(), key=lambda i: i[0] * i[1])
        if largura * vezes > nota:
            melhor, nota = sep, largura * vezes
    if not melhor:
        return None
    return _tabela(list(csv.reader(io.StringIO(texto, newline=''), delimiter=melhor)))


def _separar_nome(nome):
    return re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', re.sub(r'[_\-.]+', ' ', str(nome)))


def _registros(registros, topo=()):
    """Uma lista de registros (nome do campo → valor) vira uma tabela com cabeçalho."""
    campos = list(dict.fromkeys(c for r in registros for c in r))
    return _tabela([*topo, [_separar_nome(c) for c in campos], *[[r.get(c, '') for c in campos] for r in registros]])


def _ofx(texto):
    registros, moeda = [], ''
    for bloco in re.split(r'(?i)<STMTTRN>', texto)[1:]:
        corpo = re.split(r'(?i)</STMTTRN>', bloco)[0]
        campos = {k.upper(): v.strip() for k, v in re.findall(r'<([A-Za-z0-9.]+)>([^<\r\n]*)', corpo) if v.strip()}
        registros.append({k: v[:8] if k.startswith('DT') else v for k, v in campos.items()})
    moedas = re.findall(r'(?i)<CURDEF>\s*(\w{3})', texto)
    if len(set(moedas)) > 1:
        # Várias contas no mesmo arquivo: cada lançamento leva a moeda da sua.
        i = -1
        for m in re.finditer(r'(?i)<CURDEF>\s*(\w{3})|<STMTTRN>', texto):
            if m.group(1):
                moeda = m.group(1)
            else:
                i += 1
                registros[i]['CURDEF'] = moeda
    elif moedas:
        moeda = moedas[0]
    if not registros:
        raise ArquivoVazio('O arquivo OFX não tem lançamentos.')
    return _registros(registros, [['CURDEF', moeda]] if moeda else [])


def _qif(texto):
    nomes = {'D': 'Date', 'T': 'Amount', 'P': 'Payee', 'M': 'Memo', 'N': 'Number', 'L': 'Category'}
    registros = []
    for bloco in re.split(r'(?m)^\^\s*$', texto):
        campos = {nomes[x[0]]: x[1:].strip() for x in bloco.strip().splitlines() if x and x[0] in nomes}
        if campos:
            registros.append(campos)
    return _registros(registros)


def _mt940(texto):
    moeda = re.search(r':60[FM]:[DC]\d{6}([A-Z]{3})', texto)
    registros = []
    for m in re.finditer(r'(?ms)^:61:(\d{6})(?:\d{4})?(R?[DC])[A-Z]?(\d+,\d*)([^\r\n]*)(.*?)(?=^:6[1245]|^-|\Z)', texto):
        info = re.search(r'(?ms)^:86:(.*?)(?=^:|\Z)', m.group(5))
        d = m.group(1)
        registros.append({'Date': f'20{d[:2]}-{d[2:4]}-{d[4:]}', 'Type': m.group(2), 'Amount': m.group(3),
                          'Description': ' '.join((info.group(1) if info else m.group(4)).split())})
    return _registros(registros, [['Currency', moeda.group(1)]] if moeda else [])


def _json(dados):
    listas = []

    def procurar(no):
        if isinstance(no, list):
            if no and all(isinstance(x, dict) for x in no):
                listas.append(no)
            for x in no:
                procurar(x)
        elif isinstance(no, dict):
            for x in no.values():
                procurar(x)

    def achatar(d, antes=''):
        saida = {}
        for k, v in d.items():
            if isinstance(v, dict):
                saida.update(achatar(v, f'{antes}{k} '))
            elif not isinstance(v, list):
                saida[f'{antes}{k}'] = v
        return saida

    procurar(dados)
    if not listas:
        return None
    return _registros([achatar(x) for x in max(listas, key=len)[:_MAX_LINHAS]])


def _xml(raiz):
    if any(_nome(e) == 'Workbook' for e in [raiz]):
        return _excel_xml(raiz)

    def folhas_de(el, antes=''):
        saida = {}
        for f in el:
            nome = f'{antes}{_nome(f)}'
            for k, v in f.attrib.items():
                saida[f'{nome} {k.rsplit("}", 1)[-1]}'] = v
            if len(f):
                saida.update(folhas_de(f, f'{nome} '))
            elif (f.text or '').strip():
                saida.setdefault(nome, f.text.strip())
        return saida

    grupos = {}
    for el in raiz.iter():
        if len(el) and el is not raiz:
            grupos.setdefault(_nome(el), []).append(el)
    notas = {}
    for nome, els in grupos.items():
        campos = max(len(folhas_de(e)) for e in els[:20])
        if campos >= 3 and (len(els) > 1 or nome == 'Ntry'):
            notas[nome] = len(els) * min(campos, 12)
    if not notas:
        return None
    escolhidos = grupos[max(notas, key=notas.get)]
    dentro = {id(e) for x in escolhidos for e in x.iter()}
    topo = [[_nome(e), e.text.strip()] for e in raiz.iter()
            if id(e) not in dentro and not len(e) and (e.text or '').strip()][:10]
    return [_registros([folhas_de(e) for e in escolhidos[:_MAX_LINHAS]], topo)]


def _excel_xml(raiz):
    """Excel 2003 em XML, que muitos bancos entregam com a extensão .xls."""
    folhas = []
    for tabela in (e for e in raiz.iter() if _nome(e) == 'Table'):
        linhas = []
        for row in (e for e in tabela if _nome(e) == 'Row'):
            linha = []
            for cel in (e for e in row if _nome(e) == 'Cell'):
                indice = _attr(cel, 'Index')
                if indice:
                    linha += [''] * (int(indice) - 1 - len(linha))
                dado = next((e for e in cel if _nome(e) == 'Data'), None)
                linha.append('' if dado is None else _valor_tipado(''.join(dado.itertext()), _attr(dado, 'Type')))
            linhas.append(linha)
        folhas.append(_tabela(linhas))
    return folhas


def _valor_tipado(texto, tipo):
    try:
        if tipo in ('Number', 'float', 'currency', 'percentage'):
            return float(texto)
        if tipo in ('DateTime', 'date'):
            return datetime.datetime.fromisoformat(texto[:19])
    except ValueError:
        pass
    return texto


def _html(texto):
    from bs4 import BeautifulSoup
    sopa = BeautifulSoup(texto, 'html.parser')
    for x in sopa(['script', 'style']):
        x.decompose()
    folhas = []
    for t in sopa.find_all('table'):
        if t.find('table'):
            continue
        linhas = [[' '.join(c.get_text(' ').split()) for c in tr.find_all(['td', 'th'])] for tr in t.find_all('tr')]
        folha = _tabela(linhas)
        if not folha.linhas:
            continue
        if folhas and len(folhas[-1].linhas[0]) == len(folha.linhas[0]):
            folhas[-1].linhas += folha.linhas   # há bancos que fazem uma tabela por linha
        else:
            folhas.append(folha)
    return folhas or [_texto_corrido(sopa.get_text('\n'))]


def _abrir_texto(dados):
    texto = _decodificar(dados)
    if not texto.strip():
        raise ArquivoVazio('O arquivo está vazio.')
    if sum(1 for c in texto[:4000] if (ord(c) < 32 and c not in '\r\n\t\f') or c == '\ufffd') > 0.02 * len(texto[:4000]):
        raise FormatoNaoSuportado('Este tipo de arquivo não é um extrato que eu consiga abrir.')
    inicio = texto.lstrip()[:3000].lower()
    if '<ofx>' in texto.lower():
        return [_ofx(texto)]
    if '<html' in inicio or '<!doctype html' in inicio or inicio.startswith('<table'):
        return _html(texto)
    if inicio.startswith('<'):
        try:
            # Em bytes, para valer a codificação que o próprio XML declara.
            folhas = _xml(ET.fromstring(dados))
        except ET.ParseError:
            folhas = _html(texto) if '<tr' in texto.lower() else None
        if folhas:
            return folhas
        raise FormatoNaoSuportado('Abri o XML, mas não encontrei nele uma lista de lançamentos.')
    if inicio[:1] in '{[':
        try:
            folha = _json(json.loads(texto))
        except ValueError:
            folha = None
        if folha:
            return [folha]
    if inicio.startswith('!'):
        folha = _qif(texto)
        if folha.linhas:
            return [folha]
    if ':61:' in texto and ':60' in texto:
        folha = _mt940(texto)
        if folha.linhas:
            return [folha]
    return [_delimitado(texto) or _texto_corrido(texto)]


# ── Arquivos compactados: Excel, ODS, Word e ZIP ─────────────────────────────

def _excel(dados, engine):
    import pandas as pd
    try:
        folhas = pd.read_excel(io.BytesIO(dados), sheet_name=None, header=None, dtype=object, engine=engine)
    except Exception as e:
        if 'encrypt' in str(e).lower():
            raise ArquivoComSenha('O arquivo está protegido com senha. Tire a senha e envie de novo.') from e
        raise ArquivoIlegivel('O arquivo Excel está danificado e não abre.') from e
    return [_tabela(f.values.tolist()) for f in folhas.values()]


def _ods(xml):
    folhas = []
    for tabela in (e for e in ET.fromstring(xml).iter() if _nome(e) == 'table'):
        linhas = []
        for row in (e for e in tabela.iter() if _nome(e) == 'table-row'):
            linha = []
            for cel in row:
                if _nome(cel) not in ('table-cell', 'covered-table-cell'):
                    continue
                tipo = _attr(cel, 'value-type')
                bruto = _attr(cel, 'date-value') if tipo == 'date' else _attr(cel, 'value')
                texto = '\n'.join(''.join(p.itertext()) for p in cel if _nome(p) == 'p')
                valor = _valor_tipado(bruto, tipo) if bruto and tipo else texto
                linha += [valor] * min(int(_attr(cel, 'number-columns-repeated') or 1), 50)
            linhas.append(linha)
        folhas.append(_tabela(linhas))
    return folhas


def _docx(xml):
    raiz = ET.fromstring(xml)

    def texto(el):
        return ' '.join(''.join(t.text or '' for t in p.iter() if _nome(t) == 't') for p in el.iter() if _nome(p) == 'p')

    folhas = [_tabela([[texto(c) for c in tr if _nome(c) == 'tc'] for tr in t if _nome(tr) == 'tr'])
              for t in raiz.iter() if _nome(t) == 'tbl']
    return [f for f in folhas if f.linhas] or [_texto_corrido('\n'.join(texto(p) for p in raiz.iter() if _nome(p) == 'p'))]


def _abrir_zip(dados, dentro_de_zip):
    try:
        z = zipfile.ZipFile(io.BytesIO(dados))
        nomes = [i.filename for i in z.infolist() if not i.is_dir()]
        if sum(i.file_size for i in z.infolist()) > _MAX_ABERTO:
            raise FormatoNaoSuportado('O arquivo é grande demais depois de aberto.')
        if 'xl/workbook.bin' in nomes:
            raise FormatoNaoSuportado('Ainda não abro Excel binário (.xlsb). Guarde-o como .xlsx e envie de novo.')
        if 'xl/workbook.xml' in nomes:
            return _excel(dados, 'openpyxl')
        if 'word/document.xml' in nomes:
            return _docx(z.read('word/document.xml'))
        if 'content.xml' in nomes:
            return _ods(z.read('content.xml'))
        if dentro_de_zip:
            raise FormatoNaoSuportado('O ZIP tem outro ZIP dentro. Envie os extratos soltos.')
        if any(i.flag_bits & 1 for i in z.infolist()):
            raise ArquivoComSenha('O ZIP está protegido com senha. Tire a senha e envie de novo.')
        folhas, erro = [], None
        for nome in nomes[:20]:
            if nome.startswith('__MACOSX') or nome.rsplit('/', 1)[-1].startswith('.'):
                continue
            try:
                folhas += abrir(z.read(nome), dentro_de_zip=True)
            except (ArquivoVazio, FormatoNaoSuportado, ArquivoImagem, ArquivoComSenha, ArquivoIlegivel) as e:
                erro = e
        if not folhas:
            raise erro or ArquivoVazio('O ZIP está vazio.')
        return folhas
    except (zipfile.BadZipFile, ET.ParseError, KeyError) as e:
        raise ArquivoIlegivel('O arquivo está danificado e não abre.') from e


# ── PDF ──────────────────────────────────────────────────────────────────────

def _pdf(dados):
    import pdfplumber
    linhas = []
    try:
        with pdfplumber.open(io.BytesIO(dados)) as pdf:
            for pagina in pdf.pages:
                grupos = []
                for w in sorted(pagina.extract_words(), key=lambda w: (w['top'], w['x0'])):
                    if grupos and abs(w['top'] - grupos[-1][0]['top']) <= 3:
                        grupos[-1].append(w)
                    else:
                        grupos.append([w])
                for g in grupos:
                    g.sort(key=lambda w: w['x0'])
                    largura = sum(w['x1'] - w['x0'] for w in g) / max(sum(len(w['text']) for w in g), 1)
                    linhas.append(_linha_de_palavras([(w['x0'], w['x1'], w['text']) for w in g], 2 * largura))
    except Exception as e:
        if 'Password' in f'{type(e).__name__} {e!r} {e.__cause__!r} {e.__context__!r}':
            raise ArquivoComSenha('O PDF está protegido com senha. Tire a senha e envie de novo.') from e
        raise ArquivoIlegivel('O PDF está danificado e não abre.') from e
    if not linhas:
        return [_paginas_digitalizadas(dados)]
    return [Folha('texto', linhas[:_MAX_LINHAS])]


def _jpeg(imagem):
    imagem = imagem.convert('RGB')
    imagem.thumbnail((_LADO, _LADO))
    for qualidade in (85, 70, 55, 40):
        saida = io.BytesIO()
        imagem.save(saida, 'JPEG', quality=qualidade)
        if saida.tell() <= _MAX_JPEG:
            break
    return saida.getvalue()


def _paginas_digitalizadas(dados):
    import pypdfium2
    pdf = pypdfium2.PdfDocument(dados)
    try:
        if len(pdf) > _MAX_PAGINAS_IMAGEM:
            raise FormatoNaoSuportado(f'Este PDF digitalizado tem {len(pdf)} páginas. Envie até {_MAX_PAGINAS_IMAGEM} de cada vez.')
        return Folha('imagem', [_jpeg(p.render(scale=_LADO / max(p.get_size())).to_pil()) for p in pdf])
    finally:
        pdf.close()


def _foto(dados):
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        return Folha('imagem', [_jpeg(ImageOps.exif_transpose(Image.open(io.BytesIO(dados))))])
    except UnidentifiedImageError as e:
        raise ArquivoImagem('Não consigo abrir este tipo de foto. Guarde-a como JPG ou PNG e envie de novo.') from e
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        raise ArquivoImagem('A foto está danificada ou é grande demais. Tire outra e envie de novo.') from e


def abrir(dados, dentro_de_zip=False):
    """Lista de Folha com o conteúdo do arquivo. Levanta ExtratoError com o motivo quando não abre."""
    if not dados.strip():
        raise ArquivoVazio('O arquivo está vazio.')
    if dados.startswith(_IMAGENS) or (dados[:4] == b'RIFF' and dados[8:12] == b'WEBP') or dados[4:12] in (
            b'ftypheic', b'ftypheix', b'ftypmif1', b'ftypavif'):
        return [_foto(dados)]
    if b'%PDF' in dados[:1024]:
        folhas = _pdf(dados)
    elif dados[:4] == b'PK\x03\x04':
        folhas = _abrir_zip(dados, dentro_de_zip)
    elif dados[:4] == b'\xd0\xcf\x11\xe0':
        if 'EncryptedPackage'.encode('utf-16-le') in dados:
            raise ArquivoComSenha('O arquivo está protegido com senha. Tire a senha e envie de novo.')
        folhas = _excel(dados, 'xlrd')
    else:
        folhas = _abrir_texto(dados)
    folhas = [f for f in folhas if f.linhas]
    if not folhas:
        raise ArquivoVazio('O arquivo não tem conteúdo.')
    return folhas
