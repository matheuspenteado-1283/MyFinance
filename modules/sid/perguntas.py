"""Entende as perguntas mais comuns sobre os lançamentos. Só lê: nunca altera nada."""
import re

from . import areas
from .comandos import _RUIDO, _filtro, _parecida

SOBRE = ('Consulto os seus dados em todo o MyFinance: despesas, receitas, planejamento, investimentos, reservas, trader, '
         'impostos, empréstimos, contas e categorias. Também corrijo e lanço despesas e receitas. Pode perguntar '
         '“quanto gastei em Mercado este mês?” ou “quanto tenho investido?”, pedir “tudo que for Uber é Transporte” ou lançar '
         '“25 euros de almoço hoje”. Antes de mexer no que já está gravado, peço sempre a sua confirmação.')
_SOBRE = re.compile(r'(?<!\w)(?:ajuda$|o que (?:voce|tu|a sid|e que) (?:\w+ )?(?:faz|fazes|sabe|sabes|consegue|consegues)'
                    r'|(?:consulta|acessa|acede|ve|le)s? (?:a?os )?(?:meus )?(?:dados|lancamentos)$)')
_GATILHO = re.compile(
    r'(?:(?:me|voce|pode|podes|consegue|consegues|sid|e|a|o) )*(?:'
    r'(?:quant[oa]s?|quais|qual|onde|em que|o que|list\w*|mostr\w*|ver|veja|som[ae]\w*|total|resumo)(?!\w)'
    r'|(?:tem|tenho|ha|houve|existe\w*) (?:algum\w* )?(?:lancament|despes|gast|compr|receit)\w*)')
_ASSUNTO = re.compile(r'(?:(?:os|as|meus|minhas) )*(?:gastos?|despesas?|receitas?|lancamentos?|compras?)(?!\w)')
_POR = re.compile(r'(?<!\w)(?:(?:por|em cada|a cada|cada) (categoria|mes|conta|moeda)|(mes) a mes)(?!\w)')
_FORA = re.compile(r'(?<!\w)(?:cotac|cambio)')
_RUIDO_PERGUNTA = _RUIDO | set('''quanto quantos quantas quanta quais qual foi foram eu me ja gastei gastamos gasto gastou
    gastar paguei pagamos recebi recebemos receita receitas ganhei entrou lista liste listar listas mostra mostre mostrar
    ver veja ha houve existe existem tenho feito feita feitos feitas fiz fizemos total soma some somar meu minha meus minhas
    maior maiores mais caro cara caros caras alto alta altos altas resumo pelo pela com por sid voce pode onde que
    gravei lancei registro registros algum alguma alguns algumas ate agora dinheiro categoria categorias
    conta contas mes meses agente = e entre'''.split())


def interpretar(s, ctx, hoje, solta=False):
    """`s` já vem normalizada. `solta`: aceita também "gastos de novembro", sem palavra de pergunta."""
    if _SOBRE.search(s):
        return {'acao': 'conversa', 'resposta': SOBRE}
    op = areas.interpretar(s, ctx, hoje, bool(_GATILHO.match(s)), solta)
    if op:
        return op
    if not (_GATILHO.match(s) or (solta and _ASSUNTO.match(s))):
        return None
    if re.search(r'(?<!\w)(?:gastou|pagou|parte d[aeo])(?!\w)', s) and any(
            re.search(rf'(?<!\w){re.escape(p.lower())}(?!\w)', s) for p in ctx['pagadores']):
        return {'acao': 'conversa', 'resposta': 'Ainda não separo os gastos por pessoa. '
                                                'Em Despesas Mensais, os totais de cada um aparecem no topo.'}
    if re.search(r'(?<!\w)(?:gast|pagu|pagam|despesa|compr)', s):
        tipo = 'despesa'
    elif re.search(r'(?<!\w)(?:receb|receit|ganh|entrad|entrou|renda(?!\w)|rendimento)', s):
        tipo = 'receita'
    else:
        tipo = None

    if re.search(r'(?<!\w)(?:medi[ao]s?|duplicad\w*|repetid\w*)(?!\w)', s):
        return {'acao': 'conversa', 'resposta': 'Ainda não calculo médias nem procuro repetidos. Consigo dar totais por '
                                                'mês, categoria, conta ou moeda, por exemplo “quanto gastei por mês em 2026?”.'}
    por = None
    m = _POR.search(s)
    if m:
        por = m.group(1) or m.group(2)
        s = s[:m.start()] + ' ' + s[m.end():]
    mais = re.search(r'(?<!\w)mais(?! (?:de|car|alt))(?!\w)', s)
    m = re.search(r'(?:quais|qual|que) (?:foi |foram |e |sao )?(?:as? |os? )?(categoria|conta|mes)\w*(?!\w)', s)
    if mais and (m or re.match(r'(?:onde|em que)(?!\w)', s)):
        medida, por = 'total', por or (m.group(1) if m else 'categoria')
    elif re.search(r'(?<!\w)(?:maior(?:es)?(?! (?:que|do que))|mais car\w+|mais alt\w+)(?!\w)', s):
        medida = 'maiores'
    elif re.search(r'(?<!\w)quant[oa]s(?!\w)', s):
        medida = 'quantidade'
    elif por or re.search(r'(?<!\w)(?:quanto|som[ae]\w*|total|resumo)(?!\w)', s):
        medida = 'total'
    else:
        medida = 'lista'

    s = re.sub(r'(?<!\w)(?:(?:com|no|nos|tem|que tem) )*(?:o |os )?comentarios?(?!\w)', ' ', s)
    s = re.sub(r'(?<!\w)(?:entradas?|receitas?|recebimentos?|renda|rendimentos?)(?!\w)', ' ', s)
    f = _filtro(s, ctx, hoje, ruido=_RUIDO_PERGUNTA)
    texto = f.get('texto')
    if texto and not re.search(r'["“”\']', s):
        for campo, opcoes in (('categoria', ctx['despesas'] + ctx['receitas']), ('conta', ctx['contas'])):
            nome = campo not in f and _parecida(texto, opcoes)
            if nome:
                f[campo] = nome
                del f['texto']
                break
        else:
            if _FORA.search(texto):
                return {'acao': 'conversa', 'resposta': 'Ainda não consulto cotações. Vejo os seus dados no MyFinance.'}
            if len(texto.split()) > 3:
                return None  # frase comprida: o Hermes percebe-a melhor
    if tipo:
        f.pop('todos', None)
        f['tipo'] = tipo
    return {'acao': 'consultar', 'filtro': f or {'todos': True}, 'medida': medida, 'por': por}
