"""Entende as perguntas sobre o resto do app: planejamento, investimentos, trader, impostos... Só consulta."""
import re

from .comandos import _VERBOS, _filtro
from .operacoes import normalizar_texto

# A ordem conta: "saldo dos empréstimos" fala de empréstimos.
_ASSUNTOS = [(area, re.compile(rf'(?<!\w)(?:{p})(?!\w)')) for area, p in (
    ('planejamento', r'orcament\w*|planej\w*|budget|previst[oa]s?'),
    ('patrimonio', r'patrimonio'),
    ('emprestimos', r'emprest\w*|dividas?|devo|deve|devem|a receber'),
    ('reservas', r'reservas?'),
    ('investimentos', r'invest\w*|carteira|aplicac\w+|rentabilidade|rende(?:u|ram)'),
    ('trader', r'trader?s?|day ?trade|operac(?:ao|oes)|posic(?:ao|oes)|resultados?|lucros?|prejuizos?'),
    ('aliquotas', r'aliquotas?'),
    ('impostos', r'impostos?|tributos?|iva|irs|irpf|inss'),
    ('saldo', r'saldo|sobrou|sobra|poupei|economizei'),
)]
_COMECO = re.compile(r'(?:e |sid |entao )*(?:como (?:esta|estao|estava|anda|andam|vai|vao|foi|foram)|quem|estou|estourei|passei'
                     r'|ultrapassei|sobrou)(?!\w)')
# "Quanto gastei em impostos" é sobre as despesas dessa categoria, não sobre o módulo Impostos.
_DE_LANCAMENTOS = re.compile(r'(?<!\w)(?:gast|despes|lancament|compr(?:a|ei|amos)|recebi|recebemos|receit)')
_SENHA = re.compile(r'(?<!\w)(?:senhas?|password|palavras? passe|dados de acesso|pin)(?!\w)')
_POR = re.compile(r'(?<!\w)(?:(?:por|em cada|a cada|cada) (categoria|mes|conta|banco|moeda|tipo|ativo|simbolo|pessoa)|(mes) a mes)(?!\w)')
_QUANTIA = re.compile(r'(?:r\$|€|us\$) ?\d|\d ?(?:€|euros?|eur|reais|real|brl|dolar(?:es)?|usd)(?!\w)')
_LISTA = set('''quais qual quantas quantos sao as os a o minhas meus minha tenho lista liste listar mostra mostre mostrar me ver
    veja todas todos cadastradas registradas registadas existem ha tem bancarias de das no app eu voce conhece e'''.split())
_RUIDO = set('''tudo todo todos todas o a os as que for foi foram com da das do dos de na nas no nos em aparece e um uma
    quanto quantos quantas quanta quais qual quem como esta estao anda andam vai vao estou eu me meu minha meus minhas ja
    ainda ate agora atual atuais atualmente neste momento falta faltam para pra gastar gastei gastamos gasto gastos gastou
    usei usado despesa despesas receita receitas categoria categorias tenho temos tem ha houve ao total valor valores
    lista liste listar mostra mostre mostrar ver veja soma resumo lucro prejuizo ganhei ganhamos ganho perdi perda perdas
    dei deu deram rendeu rendem mais menos maior maiores paguei pagamos pago pagar pagos pagas emprestei emprestado
    deve devem devo receber aberto dinheiro dentro fora passei passou passaram estourei ultrapassei sobrou por voce sid
    feito fiz fizemos ativo ativos simbolo conta banco bancaria limite liquido estimado guardado aplicado sobre meses mes
    esse essa este esta desse dessa deste desta foi teve tive parado final data sao posso podemos quero saber euros'''.split())


def _so_a_lista(s):
    resto = set(s.split()) - _LISTA
    if resto == {'contas'}:
        return 'contas'
    if resto == {'contas', 'categorias'}:
        return 'cadastros'
    if resto and 'categorias' in resto and resto <= {'categorias', 'despesa', 'despesas', 'receita', 'receitas'}:
        return 'categorias'
    return None


def interpretar(s, ctx, hoje, pergunta, solta=False):
    """`pergunta`: a frase já começa por quanto, quais, mostra... Devolve a operação ou None."""
    if _SENHA.search(s) and not re.match(_VERBOS, s):
        return {'acao': 'conversa', 'resposta': 'Não leio nem mostro senhas ou dados de acesso. '
                                                'Pode vê-los em Cadastros, nas suas contas.'}
    lista = pergunta and _so_a_lista(s)
    if lista:
        return _operacao(lista, {})
    achado = next(((area, m) for area, p in _ASSUNTOS for m in [p.search(s)] if m), None)
    if not achado:
        if pergunta and re.search(r'(?<!\w)quanto (?:eu )?tenho(?: ao todo| no total| em tudo)?$', s):
            return _operacao('patrimonio', {})
        return None
    area, m = achado
    inicio = re.sub(r'^(?:(?:o|a|os|as|meu|minha|meus|minhas) )+', '', s)
    if not (pergunta or _COMECO.match(s) or (solta and (_ASSUNTOS_POR_AREA[area].match(inicio) or (
            area == 'planejamento' and re.match(r'(?:despesas?|receitas?|gastos?)(?!\w)', inicio))))):
        return None
    if not pergunta and _QUANTIA.search(s):
        # "Emprestei 100 euros ao João" conta o que aconteceu: não é uma pergunta.
        return {'acao': 'conversa', 'resposta': 'Nessa parte do MyFinance ainda só consulto. Para lançar, use a tela dela no menu.'}
    if area not in ('planejamento', 'saldo') and _DE_LANCAMENTOS.search(s):
        return None
    composta = [c for c in map(normalizar_texto, ctx['despesas'] + ctx['receitas']) if ' ' in c]
    if area != 'planejamento' and any(re.search(rf'(?<!\w){re.escape(c)}(?!\w)', s) for c in composta):
        return None  # "imposto de renda" pode ser uma categoria do próprio usuário
    if area == 'saldo' and re.search(r'(?<!\w)(?:conta|contas|banco)(?!\w)', s):
        return {'acao': 'conversa', 'resposta': 'O MyFinance não guarda o saldo dos bancos. Posso dizer o saldo do mês, '
                                                'que são as receitas menos as despesas: “qual é o saldo deste mês?”.'}
    extra = {'pagos': True} if area == 'impostos' and re.search(r'(?<!\w)(?:pagu|paga|pago)', s) else {}
    por = _POR.search(s)
    if por:
        s = s[:por.start()] + ' ' + s[por.end():]
        extra['por'] = {'banco': 'conta', 'simbolo': 'ativo'}.get(por.group(1), por.group(1) or por.group(2))
    tipo = 'receita' if re.search(r'(?<!\w)(?:receit|receb)', s) else 'despesa' if re.search(
        r'(?<!\w)(?:despes|gast)', s) else None
    # O nome do imposto (IVA, IRS) é o que se procura; os outros assuntos saem da frase.
    fora = r'(?<!\w)(?:impostos?|tributos?)(?!\w)' if area == 'impostos' else _ASSUNTOS_POR_AREA[area]
    s = re.sub(r'(?<!\w)para (?=20\d\d(?!\w))', 'em ', re.sub(fora, ' ', s))
    f = _filtro(s, ctx, hoje, ruido=_RUIDO)
    f = {k: v for k, v in f.items() if k in ('texto', 'categoria', 'conta', 'mes', 'ano', 'de', 'ate')}
    if f.get('texto'):
        f['texto'] = ' '.join(p for p in f['texto'].split() if p not in _RUIDO)
    if area == 'planejamento' and tipo:
        f['tipo'] = tipo
    return _operacao(area, f, **extra)


_ASSUNTOS_POR_AREA = dict(_ASSUNTOS)


def _operacao(area, filtro, **extra):
    return {'acao': 'consultar', 'area': area, 'filtro': filtro, **extra}
