"""Datas ditas por escrito: "hoje", "semana passada", "de 01/12/2026 a 15/12/2026", "este mês"."""
import datetime
import re

_D = r'(\d{1,2})/(\d{1,2})/(20\d\d)|(20\d\d)-(\d\d)-(\d\d)'
_ANTES = r'(?:(?:no|na|nos|nas|de|do|da|desde|durante|em) )?'
_ENTRE = re.compile(rf'(?<!\w)(?:(?:de|entre|do) )?(?:o )?(?:dia )?(?:{_D}) (?:a|ate|e) (?:o )?(?:dia )?(?:{_D})(?!\w)')
_DIA = re.compile(rf'(?<!\w){_ANTES}(?:o )?(?:dia )?(?:{_D})(?!\w)')
_DIA_CURTO = re.compile(rf'(?<!\w){_ANTES}(?:o )?dia (\d{{1,2}})/(\d{{1,2}})(?![\w/])')
_CURTO = re.compile(rf'(?<!\w){_ANTES}(\d{{1,2}})/(\d{{1,2}})(?![\w/])')
_RELATIVA = re.compile(
    rf'(?<!\w){_ANTES}(hoje|ontem|anteontem|(?:[dn]?es(?:t|s)a )?semana(?: passada)?|ultim[oa]s? (\d{{1,3}}) dias'
    r'|(?:[dn]?es[ts]e )?mes(?: passado| anterior| atual)?|(?:[dn]?es[ts]e )?ano(?: passado| anterior| atual)?)(?!\w)')


def _data(ano, mes, dia):
    try:
        return datetime.date(int(ano), int(mes), int(dia))
    except ValueError:
        return None


def _completa(g):
    return _data(g[2], g[1], g[0]) if g[2] else _data(g[3], g[4], g[5])


def _curta(dia, mes, hoje):
    d = _data(hoje.year, mes, dia)
    return _data(hoje.year - 1, mes, dia) if d and d > hoje else d


def _dias(de, ate):
    return {'de': de.isoformat(), 'ate': ate.isoformat()} if de and ate else None


def achar(s, hoje, curta=False):
    """(início, fim, {'de','ate'} | {'mes'} | {'ano'}) da primeira data em `s`, ou None.
    `curta` aceita também 05/12 sem a palavra "dia"."""
    m = _ENTRE.search(s)
    if m:
        g = m.groups()
        r = _dias(_completa(g[:6]), _completa(g[6:]))
        return r and (*m.span(), r)
    m = _DIA.search(s)
    if m:
        d = _completa(m.groups())
        return d and (*m.span(), _dias(d, d))
    m = _DIA_CURTO.search(s) or (curta and _CURTO.search(s))
    if m:
        d = _curta(*m.groups(), hoje)
        return d and (*m.span(), _dias(d, d))
    for m in _RELATIVA.finditer(s):
        r = _relativa(m, hoje)
        if r:
            return (*m.span(), r)
    return None


def _relativa(m, hoje):
    t, dia = m.group(1), datetime.timedelta(days=1)
    recuo = {'hoje': 0, 'ontem': 1, 'anteontem': 2}.get(t)
    if recuo is not None:
        return _dias(hoje - recuo * dia, hoje - recuo * dia)
    if m.group(2):
        return _dias(hoje - (max(int(m.group(2)), 1) - 1) * dia, hoje)
    passado = t.endswith(('passado', 'passada', 'anterior'))
    if not passado and t in ('semana', 'mes', 'ano'):
        return None  # "por mês", "mês de novembro": sozinha, a palavra não é uma data
    if 'semana' in t:
        segunda = hoje - hoje.weekday() * dia
        return _dias(segunda - 7 * dia, segunda - dia) if passado else _dias(segunda, hoje)
    if 'mes' in t:
        d = hoje.replace(day=1) - dia if passado else hoje
        return {'mes': f'{d.year}-{d.month:02d}'}
    return {'ano': str(hoje.year - passado)}
