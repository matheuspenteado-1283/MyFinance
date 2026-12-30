"""Os mesmos três lançamentos inventados, escritos em muitos formatos de extrato.

Cada amostra é (nome do arquivo, bytes). Todas descrevem:
  2026-11-03  COMPRA CONTINENTE   -25,40
  2026-11-05  UBER TRIP           -12,00
  2026-11-10  TRANSF RECEBIDA   +1500,00
"""
import io
import json
import zipfile

import pandas as pd

ESPERADO = [('2026-11-03', 'COMPRA CONTINENTE', 25.40, True), ('2026-11-05', 'UBER TRIP', 12.00, True),
            ('2026-11-10', 'TRANSF RECEBIDA', 1500.00, False)]


def _pdf(linhas, senha=False):
    """PDF mínimo. Cada linha é um texto ou uma lista de (x, texto)."""
    pedacos = []
    for i, linha in enumerate(linhas):
        for x, texto in ([(40, linha)] if isinstance(linha, str) else linha):
            t = texto.replace('\\', r'\\').replace('(', r'\(').replace(')', r'\)')
            pedacos.append(f'BT /F1 9 Tf 1 0 0 1 {x} {800 - 14 * i} Tm ({t}) Tj ET')
    conteudo = '\n'.join(pedacos).encode('cp1252')
    objs = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
            b'<< /Length %d >>\nstream\n%s\nendstream' % (len(conteudo), conteudo),
            b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>']
    if senha:
        objs.append(b'<< /Filter /Standard /V 1 /R 2 /Length 40 /P -4 /O <' + b'41' * 32 + b'> /U <' + b'42' * 32 + b'> >>')
    fora, pos = io.BytesIO(b''), []
    fora.write(b'%PDF-1.4\n')
    for n, o in enumerate(objs, 1):
        pos.append(fora.tell())
        fora.write(b'%d 0 obj\n%s\nendobj\n' % (n, o))
    xref = fora.tell()
    fora.write(b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1) + b''.join(b'%010d 00000 n \n' % p for p in pos))
    cifra = b' /Encrypt 6 0 R /ID [<00> <00>]' if senha else b''
    fora.write(b'trailer << /Size %d /Root 1 0 R%s >>\nstartxref\n%d\n%%%%EOF' % (len(objs) + 1, cifra, xref))
    return fora.getvalue()


def _excel(folhas, engine='openpyxl'):
    saida = io.BytesIO()
    with pd.ExcelWriter(saida, engine=engine) as w:
        for nome, linhas in folhas.items():
            pd.DataFrame(linhas).to_excel(w, sheet_name=nome, index=False, header=False)
    return saida.getvalue()


def _zip(**arquivos):
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, 'w') as z:
        for nome, conteudo in arquivos.items():
            z.writestr(nome.replace('__', '/').replace('_', '.'), conteudo)
    return saida.getvalue()


_LINHAS = [['03/11/2026', 'COMPRA CONTINENTE', '-25,40'], ['05/11/2026', 'UBER TRIP', '-12,00'],
           ['10/11/2026', 'TRANSF RECEBIDA', '1.500,00']]
_CSV = 'Data;Descrição;Valor\n' + '\n'.join(';'.join(x) for x in _LINHAS) + '\n'
_TOPO = 'Banco Exemplo\nConta;000\nPeríodo;01/11/2026 a 30/11/2026\nMoeda;EUR\n\n'
_DC = 'Data Mov.;Data Valor;Descrição;Débito;Crédito;Saldo\n03/11/2026;04/11/2026;COMPRA CONTINENTE;25,40;;974,60\n' \
      '05/11/2026;05/11/2026;UBER TRIP;12,00;;962,60\n10/11/2026;10/11/2026;TRANSF RECEBIDA;;1.500,00;2.462,60\n'
_HTML = '<html><head><meta charset="utf-8"></head><body><table><tr><td>Banco Exemplo</td></tr></table><table><tr><th>Data</th>' \
        '<th>Descrição</th><th>Valor</th></tr>' + ''.join('<tr>' + ''.join(f'<td>{c}</td>' for c in x) + '</tr>' for x in _LINHAS) + '</table></body></html>'
_OFX = 'OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nENCODING:USASCII\nCHARSET:1252\n\n<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>EUR\n<BANKTRANLIST>\n' + ''.join(
    f'<STMTTRN>\n<TRNTYPE>OTHER\n<DTPOSTED>{d}120000[-3:BRT]\n<TRNAMT>{v}\n<FITID>{d}\n<MEMO>{m}\n</STMTTRN>\n'
    for d, v, m in [('20261103', '-25.40', 'COMPRA CONTINENTE'), ('20261105', '-12.00', 'UBER TRIP'), ('20261110', '1500.00', 'TRANSF RECEBIDA')]
) + '</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>'
_CAMT = '<?xml version="1.0"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><Stmt>' + ''.join(
    f'<Ntry><Amt Ccy="EUR">{v}</Amt><CdtDbtInd>{s}</CdtDbtInd><BookgDt><Dt>{d}</Dt></BookgDt><NtryDtls><TxDtls><RmtInf><Ustrd>{m}</Ustrd></RmtInf>'
    f'</TxDtls></NtryDtls></Ntry>' for d, v, s, m in [('2026-11-03', '25.40', 'DBIT', 'COMPRA CONTINENTE'), ('2026-11-05', '12.00', 'DBIT', 'UBER TRIP'),
                                                     ('2026-11-10', '1500.00', 'CRDT', 'TRANSF RECEBIDA')]) + '</Stmt></BkToCstmrStmt></Document>'
_MT940 = ':20:REF\n:25:CONTA\n:28C:1/1\n:60F:C261101EUR1000,00\n:61:2611031103D25,40NMSCNONREF\n:86:COMPRA CONTINENTE\n:61:2611051105D12,00NMSCNONREF\n' \
         ':86:UBER TRIP\n:61:2611101110C1500,00NMSCNONREF\n:86:TRANSF RECEBIDA\n:62F:C261130EUR2462,60\n'
_QIF = '!Type:Bank\nD03/11/2026\nT-25.40\nPCOMPRA CONTINENTE\n^\nD05/11/2026\nT-12.00\nPUBER TRIP\n^\nD10/11/2026\nT1,500.00\nPTRANSF RECEBIDA\n^\n'
_JSON = {'conta': 'x', 'transactions': [{'date': '2026-11-03T10:00:00Z', 'description': 'COMPRA CONTINENTE', 'amount': -25.4, 'currency': 'EUR'},
                                        {'date': '2026-11-05T10:00:00Z', 'description': 'UBER TRIP', 'amount': -12, 'currency': 'EUR'},
                                        {'date': '2026-11-10T10:00:00Z', 'description': 'TRANSF RECEBIDA', 'amount': 1500, 'currency': 'EUR'}]}
_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_DOCX = f'<w:document {_W}><w:body><w:tbl>' + ''.join('<w:tr>' + ''.join(f'<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>' for c in x) + '</w:tr>'
                                                       for x in [['Data', 'Descrição', 'Valor'], *_LINHAS]) + '</w:tbl></w:body></w:document>'
_ODS = '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" ' \
       'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:spreadsheet><table:table table:name="F">' + ''.join(
           '<table:table-row>' + ''.join(f'<table:table-cell><text:p>{c}</text:p></table:table-cell>' for c in x)
           + '<table:table-cell table:number-columns-repeated="1000"/></table:table-row>' for x in [['Data', 'Descrição', 'Valor'], *_LINHAS]) + \
       '<table:table-row table:number-rows-repeated="1048000"><table:table-cell/></table:table-row></table:table></office:spreadsheet></office:body></office:document-content>'

AMOSTRAS = {
    'csv simples': ('a.csv', _CSV.encode()),
    'csv com linhas do banco no topo': ('a.csv', (_TOPO + _CSV).encode()),
    'csv com acentos antigos': ('a.csv', (_TOPO + _CSV).encode('cp1252')),
    'csv utf-16': ('a.csv', _CSV.replace(';', '\t').encode('utf-16')),
    'csv débito e crédito': ('a.csv', _DC.encode()),
    'csv débito e crédito com topo': ('a.csv', (_TOPO + _DC).encode('cp1252')),
    'csv em inglês': ('a.csv', b'Date,Description,Amount,Currency\n2026-11-03,COMPRA CONTINENTE,-25.40,EUR\n2026-11-05,UBER TRIP,-12.00,EUR\n2026-11-10,TRANSF RECEBIDA,"1,500.00",EUR\n'),
    'csv com vírgula e decimais entre aspas': ('a.csv', ('Data,Descrição,Valor\n' + '\n'.join(f'{a},{b},"{c}"' for a, b, c in _LINHAS)).encode()),
    'csv sem cabeçalho': ('a.csv', '\n'.join(';'.join(x) for x in _LINHAS).encode()),
    'csv com coluna D/C': ('a.csv', 'Data;Histórico;Valor;D/C\n03/11/2026;COMPRA CONTINENTE;25,40;D\n05/11/2026;UBER TRIP;12,00;D\n10/11/2026;TRANSF RECEBIDA;1.500,00;C\n'.encode()),
    'csv com sinal no fim': ('a.csv', _CSV.replace('-25,40', '25,40-').replace('-12,00', '12,00-').encode()),
    'csv com parênteses': ('a.csv', _CSV.replace('-25,40', '(25,40)').replace('-12,00', '(12,00)').encode()),
    'csv com D/C junto do valor': ('a.csv', _CSV.replace('-25,40', '25,40 D').replace('-12,00', '12,00 D').replace('1.500,00', '1.500,00 C').encode()),
    'csv com rodapé': ('a.csv', (_CSV + ';Saldo final;2.462,60\nDocumento sem valor legal\n').encode()),
    'csv com nomes de coluna desconhecidos': ('a.csv', _CSV.replace('Data;Descrição;Valor', 'Dia;Referência;Total').encode()),
    'tsv': ('a.tsv', _CSV.replace(';', '\t').encode()),
    'txt delimitado': ('a.txt', _CSV.replace(';', '|').encode()),
    'txt em colunas': ('a.txt', '\n'.join(f'{a}  {b:<30}{c:>12}' for a, b, c in _LINHAS).encode()),
    'xlsx simples': ('a.xlsx', _excel({'F': [['Data', 'Descrição', 'Valor'], *_LINHAS]})),
    'xlsx com topo e números': ('a.xlsx', _excel({'F': [['Banco Exemplo', None, None], ['Moeda', 'EUR', None], [None, None, None], ['Data', 'Descrição', 'Montante'], [pd.Timestamp('2026-11-03'), 'COMPRA CONTINENTE', -25.4], [pd.Timestamp('2026-11-05'), 'UBER TRIP', -12], [pd.Timestamp('2026-11-10'), 'TRANSF RECEBIDA', 1500]]})),
    'xlsx na segunda folha': ('a.xlsx', _excel({'Capa': [['Banco Exemplo'], ['Extrato']], 'Movimentos': [['Data', 'Descrição', 'Valor'], *_LINHAS]})),
    'xlsx com extensão xls': ('a.xls', _excel({'F': [['Data', 'Descrição', 'Valor'], *_LINHAS]})),
    'html com extensão xls': ('a.xls', _HTML.encode()),
    'csv com extensão xls': ('a.xls', _CSV.replace(';', '\t').encode('cp1252')),
    'html': ('a.html', _HTML.encode()),
    'ods': ('a.ods', _zip(mimetype='application/vnd.oasis.opendocument.spreadsheet', content_xml=_ODS)),
    'docx': ('a.docx', _zip(word__document_xml=_DOCX)),
    'ofx': ('a.ofx', _OFX.encode('cp1252')),
    'qfx': ('a.qfx', _OFX.encode('cp1252')),
    'ofx com extensão txt': ('a.txt', _OFX.encode('cp1252')),
    'camt.053': ('a.xml', _CAMT.encode()),
    'mt940': ('a.sta', _MT940.encode()),
    'qif': ('a.qif', _QIF.encode()),
    'json': ('a.json', json.dumps(_JSON).encode()),
    'zip com csv': ('a.zip', _zip(extrato_csv=_CSV)),
    'sem extensão': ('extrato', _CSV.encode()),
    'pdf com sinal': ('a.pdf', _pdf(['Banco Exemplo  Moeda: EUR', *[f'{a}  {b}  {c}' for a, b, c in _LINHAS]])),
    'pdf com mês por extenso': ('a.pdf', _pdf(['Extrato 2026 EUR', '03 NOV COMPRA CONTINENTE -25,40', '05 NOV UBER TRIP -12,00', '10 NOV TRANSF RECEBIDA 1.500,00'])),
    'pdf com data e ano por extenso': ('a.pdf', _pdf(['Extrato EUR', '3 de novembro de 2026 COMPRA CONTINENTE -25,40', '5 de novembro de 2026 UBER TRIP -12,00', '10 de novembro de 2026 TRANSF RECEBIDA 1.500,00'])),
    'pdf com data em pontos': ('a.pdf', _pdf(['Extrato EUR', '03.11.2026 COMPRA CONTINENTE -25,40', '05.11.2026 UBER TRIP -12,00', '10.11.2026 TRANSF RECEBIDA 1.500,00'])),
    'pdf com data ao contrário': ('a.pdf', _pdf(['Extrato EUR', '2026/11/03 COMPRA CONTINENTE -25,40', '2026/11/05 UBER TRIP -12,00', '2026/11/10 TRANSF RECEBIDA 1.500,00'])),
    'pdf com D/C': ('a.pdf', _pdf(['Extrato EUR', '03/11/2026 COMPRA CONTINENTE 25,40 D', '05/11/2026 UBER TRIP 12,00 D', '10/11/2026 TRANSF RECEBIDA 1.500,00 C'])),
    'pdf só com saldo a dizer o sinal': ('a.pdf', _pdf(['Extrato EUR', 'Saldo inicial 1.000,00', '03/11/2026 COMPRA CONTINENTE 25,40 974,60', '05/11/2026 UBER TRIP 12,00 962,60', '10/11/2026 TRANSF RECEBIDA 1.500,00 2.462,60'])),
    'pdf em inglês': ('a.pdf', _pdf(['Statement EUR', 'Nov 3, 2026 COMPRA CONTINENTE -25.40', 'Nov 5, 2026 UBER TRIP -12.00', 'Nov 10, 2026 TRANSF RECEBIDA 1,500.00'])),
    'pdf com data só no título do dia': ('a.pdf', _pdf(['Extrato EUR', '03 NOV 2026', 'COMPRA CONTINENTE -25,40', '05 NOV 2026', 'UBER TRIP -12,00', '10 NOV 2026', 'TRANSF RECEBIDA 1.500,00'])),
    'pdf com colunas débito e crédito': ('a.pdf', _pdf(['Extrato EUR', [(40, 'Data'), (120, 'Descrição'), (330, 'Débito'), (420, 'Crédito'), (500, 'Saldo')],
        [(40, '03/11/2026'), (120, 'COMPRA CONTINENTE'), (330, '25,40'), (500, '974,60')], [(40, '05/11/2026'), (120, 'UBER TRIP'), (330, '12,00'), (500, '962,60')],
        [(40, '10/11/2026'), (120, 'TRANSF RECEBIDA'), (420, '1.500,00'), (500, '2.462,60')]])),
    'pdf com extensão errada': ('a.csv', _pdf(['Extrato EUR', *[f'{a}  {b}  {c}' for a, b, c in _LINHAS]])),
}

# Não se conseguem abrir: cada um tem de dizer o motivo certo.
ILEGIVEIS = {
    'foto estragada': ('a.jpg', b'\xff\xd8\xff\xe0' + b'0' * 200, 'arquivo_imagem'),
    'pdf com senha': ('a.pdf', _pdf(['x'], senha=True), 'arquivo_com_senha'),
    'vazio': ('a.csv', b'', 'arquivo_vazio'),
    'binário qualquer': ('a.bin', bytes(range(256)) * 8, 'formato_nao_suportado'),
}
DIGITALIZADO = _pdf([])

# A forma do .xls (Excel em XML) que falhou em produção em 2026-12-30, com dados inventados.
_CELULAS = [[('Conta:', 'String'), ('000', 'String')], [('Moeda:', 'String'), ('EUR', 'String')], [('Contabilístico:', 'String'), ('2462.60', 'Number')], [], [],
            [(x, 'String') for x in ('Data Operação', 'Data Valor', 'Tipo', 'Descrição', 'Débito', 'Crédito', 'Saldo Controlo', 'Cód. Aplicação Emissora')],
            *[[(d, 'DateTime'), (d, 'DateTime'), (t, 'String'), (m, 'String'), (deb, 'Number' if deb != '-' else 'String'), (cre, 'Number' if cre != '-' else 'String'),
               (s, 'Number'), ('C01', 'String')] for d, t, m, deb, cre, s in [
                ('2026-11-10', 'TRF', 'TRANSF RECEBIDA', '-', '1500', '2462.60'), ('2026-11-05', 'DEB', 'UBER TRIP', '12', '-', '962.60'),
                ('2026-11-03', 'DEB', 'COMPRA CONTINENTE', '25.4', '-', '974.60')]]]
AMOSTRAS['xls que é Excel em XML'] = ('a.xls', ('\ufeff<?xml version="1.0" encoding="utf-8"?><Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
    'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet ss:Name="F"><Table>' + ''.join('<Row>' + ''.join(
        f'<Cell><Data ss:Type="{t}">{v}</Data></Cell>' for v, t in linha) + '</Row>' for linha in _CELULAS) + '</Table></Worksheet></Workbook>').encode())


def foto():
    from PIL import Image
    saida = io.BytesIO()
    Image.new('RGB', (900, 1200), 'white').save(saida, 'PNG')
    return saida.getvalue()


def agente_ideal(amostra):
    """O que um bom agente responderia, vendo só a amostra mascarada."""
    import re
    _D = r'\d{1,2}[/.-]\d{2}[/.-]\d{4}|\d{4}[/-]\d{2}[/-]\d{2}|\d{1,2} de \w+ de \d{4}|\w{3} \d{1,2}, \d{4}|\d{1,2} [A-Z]{3}(?: \d{4})?'
    _V = r'-?\d[\d.,]*[.,]\d{2}(?: [DC])?'
    comuns = {'ordem_data': 'dma', 'decimal': ',', 'positivo': 'entrada', 'ignorar': ['saldo', 'total']}
    for f in amostra:
        if f['tipo'] == 'tabela':
            nomes = {'data': r'data|date|dtposted|\bdt\b', 'descricao': r'descri|hist[oó]r|memo|payee|ustrd', 'debito': r'd[eé]bito$', 'credito': r'cr[eé]dito$',
                     'valor': r'valor$|montante|amount|trnamt|\bamt$', 'saldo': r'saldo', 'tipo': r'^d/c$|^type$|cdt dbt ind', 'moeda': r'^currency$|ccy'}
            for n, cels in f['linhas']:
                achadas = {}
                for k, p in nomes.items():
                    achadas[k] = next((c for c, t in enumerate(cels) if re.search(p, t, re.I) and not (k == 'valor' and re.search('data', t, re.I))), None)
                if achadas['data'] is not None and achadas['descricao'] is not None and (achadas['valor'] or achadas['debito']) is not None:
                    return {'folha': f['folha'], 'cabecalho': n, 'primeira': n + 1, 'colunas': {**achadas, 'descricao': [achadas['descricao']]}, **comuns}
            for n, cels in f['linhas']:
                if re.fullmatch(_D, cels[0]) and len(cels) >= 3:
                    return {'folha': f['folha'], 'cabecalho': None, 'primeira': n, 'colunas': {'data': 0, 'descricao': [1], 'valor': 2}, **comuns}
        else:
            textos = [t for _, t in f['linhas']]
            cab = next((n for n, t in f['linhas'] if 'Débito' in t and 'Crédito' in t), None)
            for linha, linha_data in [
                    (rf'^(?P<data>{_D})\s+(?P<descricao>.+?)\s+(?P<valor>{_V})\s+(?P<saldo>{_V})$', None),
                    (rf'^(?P<data>{_D})\s+(?P<descricao>.+?)\s+(?P<valor>{_V})$', None),
                    (rf'^(?P<descricao>.+?)\s+(?P<valor>{_V})$', rf'^(?P<data>{_D})$')]:
                if sum(bool(re.search(linha, t)) for t in textos) >= 3:
                    return {'folha': f['folha'], 'cabecalho': cab, 'primeira': 0 if cab is None else cab + 1, 'linha': linha, 'linha_data': linha_data,
                            'titulos': {} if cab is None else {'debito': 'Débito', 'credito': 'Crédito'}, **comuns}
    return {}
