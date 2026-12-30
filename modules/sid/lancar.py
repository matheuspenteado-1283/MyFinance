"""Lançamentos novos pedidos por escrito: "gastei 25 euros no almoço hoje", "lança R$ 100 de mercado na conta Itaú"."""
import re

from modules.extratos.categorizer import NAO_CATEGORIZADO, Categorizador
from modules.extratos.categorizer import _normalizar as normalizar_texto
from modules.extratos.moeda import normalizar as normalizar_moeda

from . import datas, operacoes
from .comandos import _RE_MES, _mes, dobrar

_VERBO = re.compile(r'(?:(?:por favor|quero|pode|podes|sid),? )*(?:lanc\w*|adicion\w*|acrescent\w*|regist\w*|anot\w*'
                    r'|inclu\w*|insir\w*|inser\w*|cri[ae]\w*|nov[ao]|gastei|gastamos|paguei|pagamos|comprei|recebi)(?!\w)')
_EM_MASSA = re.compile(r'(?<!\w)(?:tudo|todos|todas|lancamentos|acima de|abaixo de|maior(?:es)? que|menor(?:es)? que|entre)(?!\w)')
_N = r'(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?![\d/%]|[.,]\d)'
_SIMBOLO = r'(r\$|us\$|u\$|€|£|(?:eur|brl|usd|gbp|chf)(?!\w))'
_UNIDADE = r'(€|£|(?:euros?|reais|real|dolar(?:es)?|libras?|eur|brl|usd|gbp|chf)(?!\w))'
_VALORES = [re.compile(p) for p in (
    rf'(?<![\w/.,]){_SIMBOLO} ?{_N}',
    rf'(?<![\w/.,-]){_N} ?{_UNIDADE}',
    rf'(?<=^){_N}(?!\w)',
    r'(?<![\w/.,-])(\d+[.,]\d\d)(?![\w/%]|[.,]\d)')]
_PONTAS = set('''de do da dos das com no na nos nas em um uma o a os as despesa receita compra gasto lancamento para pra
    por valor foi : - , ;'''.split())


def _numero(texto):
    if ',' in texto:
        texto = texto.replace('.', '').replace(',', '.')
    elif re.fullmatch(r'\d{1,3}(?:\.\d{3})+', texto):
        texto = texto.replace('.', '')
    return float(texto)


def interpretar(mensagem, ctx, hoje):
    original, s = dobrar(mensagem)
    m = _VERBO.match(s)
    if not m or _EM_MASSA.search(s) or re.match(r' (?:os? )?comentarios?(?!\w)', s[m.end():]):
        return None
    receita = bool(re.search(r'(?<!\w)(?:recebi|receita)(?!\w)', s))

    def tirar(a, b):
        nonlocal original, s
        original, s = f'{original[:a]} {original[b:]}', f'{s[:a]} {s[b:]}'

    def aparar():
        nonlocal original, s
        a, b = len(s) - len(s.lstrip()), len(s.rstrip())
        original, s = original[a:b], s[a:b]

    novo = {'receita': receita}
    c = re.search(r'(?:,? com)?(?: o)? comentario:? (.+)$', s)
    if c:
        novo['comentario'] = original[c.start(1):c.end(1)].strip(' "“”')
        tirar(c.start(), len(s))
    tirar(0, m.end())
    aparar()
    g = re.match(r'(?:uma? )?(?:despesa|receita|compra|gasto|lancamento)?(?: ?de)?(?: |$)', s)
    if g and re.match(r'\d', s[g.end():]):
        tirar(0, g.end())
        aparar()

    # A data sai primeiro: 05/12 não é um valor.
    d = datas.achar(s, hoje, curta=True)
    if d and d[2].get('de') and d[2]['de'] == d[2]['ate']:
        novo['data'] = d[2]['de']
        tirar(d[0], d[1])
        aparar()
    else:
        d = re.search(rf'(?<!\w)(?:(?:em|de|no|do) )?(?:mes de )?{_RE_MES}', s)
        if d:
            novo['mes'] = _mes(d, hoje)
            tirar(*d.span())
            aparar()

    for padrao in _VALORES:
        v = padrao.search(s)
        if v:
            partes = [p for p in v.groups() if p]
            numero = next(p for p in partes if p[0].isdigit())
            unidade = next((p for p in partes if not p[0].isdigit()), None)
            novo['valor'] = _numero(numero)
            if unidade:
                novo['moeda'] = 'GBP' if unidade.startswith('libra') else normalizar_moeda(unidade)
            tirar(*v.span())
            break
    else:
        return None

    for nome, opcoes in (('conta', ctx['contas']), ('categoria', ctx['despesas'] + ctx['receitas'])):
        palavra = 'conta|cartao' if nome == 'conta' else 'categoria'
        solta = r'n[ao]|pel[ao]|com [ao]' if nome == 'conta' else r'em|como'
        for o in sorted(opcoes, key=len, reverse=True):
            alvo = re.escape(normalizar_texto(o))
            a = re.search(rf'(?<!\w)(?:(?:n[ao]|d[ao]|em|como|pel[ao]|com [ao]) )?(?:{palavra}):? {alvo}(?!\w)', s) \
                or re.search(rf'(?<!\w)(?:{solta}) {alvo}(?= *$)', s)
            if a:
                novo[nome] = o
                tirar(*a.span())
                break

    palavras = original.replace('"', ' ').replace('“', ' ').replace('”', ' ').split()
    while palavras and dobrar(palavras[0])[1] in _PONTAS | {''}:
        palavras.pop(0)
    while palavras and dobrar(palavras[-1])[1] in _PONTAS | {''}:
        palavras.pop()
    descricao = ' '.join(palavras).strip(' .,;:-') or novo.get('categoria', '')
    novo['descricao'] = descricao[:1].upper() + descricao[1:]
    return {'acao': 'lancar', 'lancamento': novo}


def montar(user, novo, ctx, hoje, moeda_da_conta):
    """Lançamento completo, no formato do leitor de extratos, e a sugestão de categoria se não houver certeza."""
    moeda = novo.get('moeda') or normalizar_moeda(moeda_da_conta.get(novo.get('conta')))
    if not moeda:
        raise operacoes.OperacaoInvalida('Em que moeda foi? Escreva, por exemplo, “lança 25 euros de almoço”.')
    data = novo.get('data') or hoje.isoformat()
    achada = Categorizador.do_usuario(user).classificar(novo['descricao'], novo['receita'])
    categoria = novo.get('categoria') or achada['categoria']
    cambio = operacoes.cotacao_ou_none(data, moeda)
    t = {'data': data, 'descricao': novo['descricao'], 'valor_original': novo['valor'], 'moeda': moeda, 'cambio': cambio,
         'valor_eur': None if cambio is None else round(novo['valor'] * cambio, 2), 'pag1': novo['valor'], 'pag2': 0,
         'categoria': categoria, 'receita': novo['receita'], 'conta_bancaria': novo.get('conta') or '',
         'periodo': novo.get('mes') or data[:7], 'comentarios': novo.get('comentario') or ''}
    if novo.get('categoria') in ctx['receitas'] and novo['categoria'] not in ctx['despesas']:
        t['receita'] = True
    return t, achada, achada['sugestao'] if categoria == NAO_CATEGORIZADO else None
