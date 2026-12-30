"""Entende os pedidos mais comuns sem sair do app. O que não entender segue para o Hermes."""
import datetime
import difflib
import re
import unicodedata

from modules.extratos.categorizer import _normalizar as normalizar_texto
from modules.extratos.moeda import normalizar as normalizar_moeda

from . import datas

_MESES = ['janeiro', 'fevereiro', 'marco', 'abril', 'maio', 'junho', 'julho',
          'agosto', 'setembro', 'outubro', 'novembro', 'dezembro']
_RE_MES = (r'(?:(?P<m>0?[1-9]|1[0-2])[/-](?P<a>20\d\d)|(?P<a2>20\d\d)-(?P<m2>0[1-9]|1[0-2])'
           rf'|(?P<nome>{"|".join(_MESES)})(?:(?: de |/| )(?P<a3>20\d\d))?)(?!\w)')
_VERBOS = (r'(?:por favor |quero que |pode |podes )*(?:mud|tro[cq]|alter|colo[cq]|pass|categoriz|classifi[cq]|mar[cq]|lanc|'
           r'corrig|consider|divid|reparti|defin|mov|ponh|poe|por|met|atualiz)\w*\b')
_CONECTOR = re.compile(r'\s*(?:=|->|→)\s*|(?<!\w)(?:para|pra|como|em|sao|na|no|ser|seja)(?!\w)\s*')
_NUMERO = r'(\d+(?:[.,]\d+)?)'
# Palavras de ligação nas pontas da frase: não descrevem o lançamento.
_RUIDO = set('''tudo todo todos todas toda o a os as que for forem foi seja sejam lancamento lancamentos despesa
    despesas compra compras gasto gastos linha linhas valor valores com da das do dos de na nas no nos em aparece
    aparecer tiver tem descricao palavra nome diz dizem estao esta sao e gravado gravados gravadas'''.split())
_TUDO = re.compile(r'(?<!\w)(?:tudo|todos|todas)(?!\w)')


def _mes(m, hoje):
    if m['nome']:
        mes = _MESES.index(m['nome']) + 1
        ano = int(m['a3']) if m['a3'] else hoje.year - (mes > hoje.month)
    else:
        mes, ano = int(m['m'] or m['m2']), int(m['a'] or m['a2'])
    return f'{ano}-{mes:02d}'


def _sem_ruido(texto, ruido=_RUIDO):
    palavras = texto.strip(' .,;:!?').split()
    while palavras and palavras[0] in ruido:
        palavras.pop(0)
    while palavras and palavras[-1] in ruido:
        palavras.pop()
    return ' '.join(palavras)


def _parecida(nome, opcoes):
    """Nome completo, única opção que o contém, ou erro de digitação."""
    normais = {normalizar_texto(o): o for o in opcoes}
    if nome in normais:
        return normais[nome]
    if len(nome) < 3:
        return None
    contem = [o for n, o in normais.items() if re.search(rf'(?<!\w){re.escape(nome)}(?!\w)', n)]
    if len(contem) == 1:
        return contem[0]
    perto = difflib.get_close_matches(nome, list(normais), n=2, cutoff=0.84)
    return normais[perto[0]] if len(perto) == 1 else None


def _destino(texto, ctx, hoje):
    """'transporte', 'a moeda brl', 'conta itau', 'novembro' → o que mudar, ou None."""
    s = re.sub(r'^(?:a |o |as |os )', '', texto.strip(' .,;:!?"“”\''))
    tipo = re.match(r'(categoria|conta|moeda|periodo|mes)(?: de| do| da)? +', s)
    campo = tipo.group(1) if tipo else None
    if tipo:
        s = s[tipo.end():].strip(' "“”\'')
    categorias = ctx['despesas'] + ctx['receitas'] + ['Não Categorizado']
    exata = {normalizar_texto(c): c for c in categorias}.get(s)
    if exata and campo in (None, 'categoria'):
        return {'categoria': exata}
    if campo in (None, 'conta'):
        conta = {normalizar_texto(c): c for c in ctx['contas']}.get(s) or (campo and _parecida(s, ctx['contas']))
        if conta:
            return {'conta': conta}
    if campo in (None, 'moeda') and normalizar_moeda(s):
        return {'moeda': normalizar_moeda(s)}
    mes = re.fullmatch(_RE_MES, s)
    if mes and campo in (None, 'periodo', 'mes'):
        return {'mes': _mes(mes, hoje)}
    if not campo and s in ('receita', 'receitas', 'despesa', 'despesas'):
        return {'receita': s.startswith('receita')}
    if campo in (None, 'categoria'):
        perto = _parecida(s, categorias)
        if perto:
            return {'categoria': perto}
    return None


def _filtro(texto, ctx, hoje, campo=None, ruido=_RUIDO):
    """De quais lançamentos fala a frase. {} quando ela não o diz."""
    f = {}
    s = f' {texto} '
    citado = re.search(r'["“”\']([^"“”\']{2,})["“”\']', s)
    if citado:
        f['texto'] = citado.group(1).strip()
        s = s.replace(citado.group(0), ' ')

    def tirar(padrao):
        nonlocal s
        m = re.search(rf'(?<!\w)(?:{padrao})(?!\w)', s)
        if m:
            s = s[:m.start()] + ' ' + s[m.end():]
        return m

    if tirar(r'sem categoria|nao categorizad\w+|por categorizar'):
        f['sem_categoria'] = True
    if tirar(r'sem moeda'):
        f['sem_moeda'] = True
    m = tirar(rf'(?:acima de|maior(?:es)? (?:que|do que)|mais de|a partir de) (?:r\$|€|us\$)? ?{_NUMERO}')
    if m:
        f['valor_min'] = float(m.group(1).replace(',', '.'))
    m = tirar(rf'(?:abaixo de|menor(?:es)? (?:que|do que)|menos de|ate) (?:r\$|€|us\$)? ?{_NUMERO}')
    if m:
        f['valor_max'] = float(m.group(1).replace(',', '.'))
    data = datas.achar(s, hoje)
    if data:
        inicio, fim, quando = data
        # "gravados hoje" é o dia em que entraram no app; "de hoje" é a data da despesa.
        gravado = 'de' in quando and re.search(
            r'(?<!\w)(?:(?:foram|que) )*(?:gravad|gravei|gravou|lancou|lancad|lancei|importad|importei|adicionad|registad|registrad|inserid)'
            r'\w* *$', s[:inicio])
        if gravado:
            inicio, quando = gravado.start(), {f'gravado_{k}': v for k, v in quando.items()}
        s = s[:inicio] + ' ' + s[fim:]
        f.update(quando)
    m = 'mes' not in f and tirar(rf'(?:(?:de|em|do|no) )?(?:mes de |periodo (?:de )?)?{_RE_MES}')
    if m:
        f['mes'] = _mes(m, hoje)
    m = not {'mes', 'ano', 'de'} & set(f) and tirar(r'(?:em|de|do ano de|no ano de|ano de) (20\d\d)')
    if m:
        f['ano'] = m.group(1)
    for nome, opcoes in (('categoria', ctx['despesas'] + ctx['receitas']), ('conta', ctx['contas'])):
        for o in sorted(opcoes, key=len, reverse=True):
            if tirar(rf'(?:d?[ao] |n[ao] )?{nome} {re.escape(normalizar_texto(o))}'):
                f[nome] = o
                break
    m = tirar(r'em (?:brl|eur|usd|gbp|chf|reais|euros?|dolar(?:es)?)')
    if m:
        f['moeda'] = normalizar_moeda(m.group(0)[3:])
    if tirar(r'entradas|creditos|recebimentos|recebidos'):
        f['entradas'] = True
    if tirar(r'receitas'):
        f['tipo'] = 'receita'

    tudo = bool(_TUDO.search(s))
    # "a moeda é euro": o próprio campo é o assunto da frase, logo vale para todos.
    if campo:
        nomes = {'mes': 'periodo|mes', 'divisao': 'divisao'}.get(campo, campo)
        if re.fullmatch(rf'\s*(?:a |o )?(?:{nomes})(?: (?:de|dos|das|do|da)(?: .*)?)?\s*', s):
            s, tudo = re.sub(rf'^\s*(?:a |o )?(?:{nomes})', '', s), True
    resto = _sem_ruido(s, ruido)
    if resto and 'texto' not in f:
        f['texto'] = resto
    if not f and tudo:
        f['todos'] = True
    return f


_COMENTARIO = r'(?:campo |coluna )?(?:d[eo]s? )?comentarios?(?!\w)'
_ESCREVER = r'(?:colo[cq]|poe|ponh|por|met|adicion|acrescent|escrev|inclu|insir|inser)\w*'
_VERBO_COMENTARIO = rf'(?:{_VERBOS}|(?:substitu|edit|preench)\w*|{_ESCREVER})'
_QUAIS = r'(?P<quais>(?: (?:d[aeo]s?|em|n[ao]s?|para) .+?)??)'
_TEXTO = r'(?P<texto>.+?)'
_NO_FIM = r'(?P<fim>(?: (?:em|n[ao]s?|para) (?:tudo|todos|todas|(?:os )?lancamentos?)(?!\w).*)?)'
_PEDIDOS_COMENTARIO = [re.compile(p) for p in (
    rf'(?:apag|limp|remov|tir|elimin|exclu|delet)\w* (?:os? )?{_COMENTARIO}(?P<quais> .+)?',
    rf'(?:{_VERBO_COMENTARIO} )?(?:os? |nos? )?{_COMENTARIO}{_QUAIS}'
    rf'(?: ?[:=] ?| (?:para|pra|como|por|com) | e {_ESCREVER} ){_TEXTO}{_NO_FIM}',
    rf'{_VERBO_COMENTARIO} {_TEXTO} (?:nos?|em|como|aos?) {_COMENTARIO}(?P<quais> .+)?',
    rf'{_ESCREVER} (?:os? )?{_COMENTARIO} (?!d[aeo]s? ){_TEXTO}{_NO_FIM}',
)]
_OUTRO_PEDIDO = re.compile(r'(?:,| e) (?:.* )?(?:categori|moeda|conta(?!\w)|periodo|divid)')


def dobrar(mensagem):
    """(original limpo, versão sem acentos e em minúsculas), letra a letra: as posições coincidem."""
    original = ' '.join(unicodedata.normalize('NFC', str(mensagem)).split()).strip(' .')
    com_margem = f' {original} '
    return original, ''.join(
        '=' if c in 'éÉ' and com_margem[i] == ' ' == com_margem[i + 2]
        else unicodedata.normalize('NFD', c)[0].lower()[:1] for i, c in enumerate(original))


def _comentario(mensagem, ctx, hoje):
    """(fala de comentários?, operação ou None). O texto a escrever sai tal como o usuário o pôs."""
    original, s = dobrar(mensagem)
    if not re.search(r'(?<!\w)comentarios?(?!\w)', re.sub(r'["“][^"“”]*["”]', '', s)):
        return False, None
    if _OUTRO_PEDIDO.search(re.sub(r'["“][^"“”]*["”]', '', s)):
        return True, None
    for padrao in _PEDIDOS_COMENTARIO:
        m = padrao.fullmatch(s)
        if m:
            grupos = m.groupdict()
            texto = original[m.start('texto'):m.end('texto')].strip(' "“”\'') if 'texto' in grupos else ''
            if 'texto' in grupos and not texto:
                return True, None
            quais = f'{grupos.get("quais") or ""} {grupos.get("fim") or ""}'
            return True, {'acao': 'alterar', 'filtro': _filtro(quais, ctx, hoje) or {'todos': True},
                          'mudar': {'comentario': texto}}
    return True, None


def interpretar(mensagem, ctx, hoje=None):
    """Operação correspondente ao pedido, ou None se não o entender com segurança."""
    hoje = hoje or datetime.date.today()
    # Importados aqui porque ambos usam as funções deste módulo.
    from . import areas, lancar, perguntas
    simples = normalizar_texto(mensagem).strip(' .!?')
    op = perguntas.interpretar(simples, ctx, hoje) or lancar.interpretar(mensagem, ctx, hoje)
    if op:
        return op
    fala_de_comentarios, op = _comentario(mensagem, ctx, hoje)
    if fala_de_comentarios:
        return op
    s = re.sub(r'(?<!\w)é(?!\w)', '=', str(mensagem).lower())
    s = normalizar_texto(s).strip(' .!?')
    if not s:
        return None

    if re.fullmatch(r'(?:pode |podes |ok,? )*(?:grav|salv|guard)\w*(?: tudo| os lancamentos| agora| no myfinance)*', s):
        return {'acao': 'gravar'}
    if re.fullmatch(r'(?:desfaz|desfazer|desfaca|volta atras|anula|anular)(?: .*)?', s):
        return {'acao': 'desfazer'}
    if re.fullmatch(r'(?:confirm|aceit|aprov)\w*(?: todas?)?(?: as?)? sugest\w+(?: todas)?', s):
        return {'acao': 'confirmar_sugestoes'}
    m = re.match(r'(?:apag|exclu|remov|tir|elimin|delet)\w*\s+', s)
    if m:
        filtro = _filtro(s[m.end():], ctx, hoje)
        return {'acao': 'excluir', 'filtro': filtro} if filtro else None

    m = re.search(r'(?<![\d/])(\d{1,3}) ?% ?(?:/|e) ?(\d{1,3}) ?%|(?<![\d/])(\d{1,3}) ?/ ?(\d{1,3})(?![\d/])'
                  r'|(?<!\w)meio a meio(?!\w)|(?<!\w)(?:ao meio|metade)(?!\w)', s)
    if m:
        a, b = (int(m[1] or m[3]), int(m[2] or m[4])) if (m[1] or m[3]) else (50, 50)
        if a + b == 100:
            return _alteracao(s[:m.start()] + ' ' + s[m.end():], {'divisao': a}, ctx, hoje)
    for i, nome in enumerate(ctx['pagadores']):
        m = re.search(rf'(?<!\w)100 ?% (?:para |d[oae] |a |o )*{re.escape(normalizar_texto(nome))}(?!\w)', s)
        if m:
            return _alteracao(s[:m.start()] + ' ' + s[m.end():], {'divisao': 100 if i == 0 else 0}, ctx, hoje)

    for c in reversed(list(_CONECTOR.finditer(s))):
        destino = _destino(s[c.end():], ctx, hoje)
        if destino:
            # "Saldo em novembro" é uma pergunta, não um pedido para mudar o período.
            consulta = set(destino) == {'mes'} and areas.interpretar(simples, ctx, hoje, False, solta=True)
            if consulta:
                return consulta
            return _alteracao(s[:c.start()], destino, ctx, hoje)
    return perguntas.interpretar(simples, ctx, hoje, solta=True)


def _alteracao(quais, mudar, ctx, hoje):
    quais = re.sub(rf'^\s*{_VERBOS}', '', quais)
    filtro = _filtro(quais, ctx, hoje, campo=next(iter(mudar)))
    if set(mudar) == {'categoria'} and filtro.get('texto', '').split(' ')[:1] == ['categoria']:
        return None  # categoria de origem que não existe: não é um texto a procurar
    return {'acao': 'alterar', 'filtro': filtro, 'mudar': mudar}
