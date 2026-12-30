"""Responde às perguntas com os lançamentos do próprio usuário. Nada sai do app."""
import datetime

from .operacoes import descrever_filtro, filtrar, mes_br, plural

_MOSTRAR, _GRUPOS = 10, 12


def dinheiro(moeda, valor):
    n = f'{valor:,.2f}'.replace(',', ' ').replace('.', ',').replace(' ', '.')
    return f'{moeda or "sem moeda"} {n}'


def dia_local(criado_em, fuso):
    """Dia em que foi gravado, no relógio de quem pergunta. O banco guarda em UTC."""
    try:
        d = datetime.datetime.fromisoformat(str(criado_em).strip())
    except ValueError:
        return None
    if d.tzinfo:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return (d + datetime.timedelta(minutes=fuso)).date().isoformat()


def _totais(linhas):
    por_moeda = {}
    for t in linhas:
        por_moeda[t.get('moeda')] = por_moeda.get(t.get('moeda'), 0) + (t.get('valor_original') or 0)
    texto = ' e '.join(dinheiro(m, v) for m, v in sorted(por_moeda.items(), key=lambda x: -abs(x[1])))
    if set(por_moeda) == {'EUR'}:
        return texto
    com = [t['valor_eur'] for t in linhas if t.get('valor_eur') is not None]
    sem = len(linhas) - len(com)
    if com:
        texto += f', ou seja, {dinheiro("EUR", sum(com))} ao todo'
    return texto + (f' ({sem} sem cotação, fora da soma em EUR)' if sem else '')


def _grupos(linhas, por):
    campo = {'categoria': 'categoria', 'mes': 'periodo', 'conta': 'conta_bancaria', 'moeda': 'moeda'}[por]
    moedas = {t.get('moeda') for t in linhas}
    # Com várias moedas só a soma em EUR se pode comparar.
    unica = moedas.pop() if len(moedas) == 1 else None
    grupos, sem = {}, 0
    for t in linhas:
        proprio = unica or por == 'moeda'
        valor = t.get('valor_original') if proprio else t.get('valor_eur')
        if valor is None:
            sem += 1
            continue
        nome = t.get(campo) or 'Sem indicação'
        g = grupos.setdefault(nome, {'nome': nome, 'valor': 0, 'quantidade': 0,
                                     'moeda': (unica or nome) if proprio else 'EUR'})
        g['valor'] += valor
        g['quantidade'] += 1
    lista = sorted(grupos.values(), key=(lambda g: g['nome']) if por == 'mes' else (lambda g: -g['valor']))
    for g in lista:
        g['valor'] = round(g['valor'], 2)
        if por == 'mes' and len(g['nome']) == 7:
            g['nome'] = mes_br(g['nome'])
    return lista, sem


def responder(linhas, op, onde='gravados'):
    filtro, medida, por = op['filtro'], op['medida'], op['por']
    aviso = ''
    achadas = filtrar(linhas, filtro)
    if not achadas and filtro.get('de') and 'gravado_de' not in filtro:
        # "Feitos hoje" tanto pode ser a data da despesa como o dia em que entrou no app.
        outro = {k: v for k, v in filtro.items() if k not in ('de', 'ate')}
        outro.update(gravado_de=filtro['de'], gravado_ate=filtro.get('ate', filtro['de']))
        achadas = filtrar(linhas, outro)
        if achadas:
            aviso, filtro = f'Não há lançamentos {descrever_filtro(filtro)}. ', outro
    quais = descrever_filtro(filtro)
    if not achadas:
        return {'resposta': f'Não encontrei lançamentos {quais}'.strip() + ('.' if onde == 'gravados' else ' neste extrato.')}
    n = plural(len(achadas))
    sitio = 'neste extrato' if onde == 'extrato' else plural(len(achadas), 'gravado', 'gravados').split()[1]
    if 'gravado_de' in filtro and onde == 'gravados':
        sitio = ''
    cabeca = ' '.join(f'{n} {sitio} {quais}'.split())

    if por:
        grupos, sem = _grupos(achadas, por)
        resposta = f'{aviso}São {cabeca}: {_totais(achadas)}.'
        if len(grupos) > _GRUPOS:
            resposta += f' Mostro {_GRUPOS} de {len(grupos)}.'
        return {'resposta': resposta, 'consulta': {'grupos': grupos[-_GRUPOS:] if por == 'mes' else grupos[:_GRUPOS]}}
    if medida == 'quantidade':
        return {'resposta': f'{aviso}{"É" if len(achadas) == 1 else "São"} {cabeca}.'}
    if medida == 'total':
        if 'tipo' not in filtro and len({bool(t.get('receita')) for t in achadas}) == 2:
            partes = [f'{nome}: {_totais([t for t in achadas if bool(t.get("receita")) == r])}'
                      for nome, r in (('despesas', False), ('receitas', True))]
            return {'resposta': f'{aviso}São {cabeca}. Em {partes[0]}. Em {partes[1]}.'}
        return {'resposta': f'{aviso}{_totais(achadas)}, em {cabeca}.'}
    if medida == 'maiores':
        achadas.sort(key=lambda t: -abs(t.get('valor_eur') if t.get('valor_eur') is not None else 0))
        sem = sum(t.get('valor_eur') is None for t in achadas)
        mostrar, texto = 5, f'{aviso}Por valor em EUR, os maiores entre {cabeca}'
        texto += f' ({sem} sem cotação, no fim da lista):' if sem else ':'
    else:
        achadas.sort(key=lambda t: str(t.get('data') or ''), reverse=True)
        mostrar, texto = _MOSTRAR, f'{aviso}Encontrei {cabeca}: {_totais(achadas)}.'
    campos = ('data', 'descricao', 'valor_original', 'moeda', 'categoria')
    return {'resposta': texto, 'consulta': {'linhas': [{k: t.get(k) for k in campos} for t in achadas[:mostrar]],
                                            'mais': 0 if medida == 'maiores' else max(len(achadas) - mostrar, 0)}}
