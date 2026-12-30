"""Categorização com os dados do próprio usuário: as suas correções e o seu histórico.

Ordem: correção igual, histórico igual, correção contida na descrição. Sem resposta segura,
a categoria é "Não Categorizado" e a sugestão, se houver, espera a confirmação do usuário.
"""
import re
import unicodedata
from collections import Counter, defaultdict

from db.connection import get_connection

NAO_CATEGORIZADO = 'Não Categorizado'

# Parte dos lançamentos iguais que tem de ter a mesma categoria para ela ser aplicada.
LIMIAR_HISTORICO = 0.8
# Semelhança mínima (0 a 1) entre as palavras de duas descrições para gerar uma sugestão.
LIMIAR_SEMELHANCA = 0.5
_MIN_REGRA = 3

# Palavras que dizem como se pagou, não o quê: sozinhas não justificam uma sugestão.
_GENERICAS = set('''
    compra compras pagamento pagamentos pag pagto pgto transferencia transferencias transf trf tef ted doc pix
    enviado enviada recebido recebida mbway way cartao card debito credito deb cred direto sepa ordem conta
    boleto servicos servico multibanco levantamento saque deposito imediata para com por dos das the and
    ltda lda unipessoal
'''.split())


def _normalizar(descricao):
    s = unicodedata.normalize('NFD', str(descricao or '').lower())
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    return ' '.join(s.split())


def _palavras(normalizada):
    """Palavras que identificam o estabelecimento: sem números e sem termos genéricos."""
    return frozenset(p for p in re.findall(r'[a-z]{3,}', normalizada) if p not in _GENERICAS)


def _semelhanca(a, b):
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


class Categorizador:
    """Regras e histórico carregados uma vez por importação.

    regras: (descrição, categoria). historico: (descrição, categoria, receita, vezes).
    """

    def __init__(self, regras, historico, categorias_despesa, categorias_receita):
        self._validas = {False: set(categorias_despesa), True: set(categorias_receita)}
        self._regras = {}
        for padrao, categoria in regras:
            padrao = _normalizar(padrao)
            if padrao:
                self._regras[padrao] = categoria
        self._por_tamanho = [
            (re.compile(rf'(?<!\w){re.escape(p)}(?!\w)'), c)
            for p, c in sorted(self._regras.items(), key=lambda r: (-len(r[0]), r[0]))
            if len(p) >= _MIN_REGRA
        ]
        self._historico = defaultdict(Counter)
        for descricao, categoria, receita, vezes in historico:
            chave = _normalizar(descricao)
            if chave and vezes and self._valida(categoria, bool(receita)):
                self._historico[(chave, bool(receita))][categoria] += vezes
        self._palavras = {
            chave: palavras for chave in self._historico if (palavras := _palavras(chave[0]))
        }

    def _valida(self, categoria, receita):
        """A categoria tem de existir na lista do usuário. Sem lista, vale o que ele já usou."""
        if not categoria or categoria == NAO_CATEGORIZADO:
            return False
        lista = self._validas[receita]
        return categoria in lista if lista else categoria not in self._validas[not receita]

    @classmethod
    def do_usuario(cls, user_email):
        conn = get_connection()
        try:
            regras = conn.execute(
                'SELECT padrao_descricao, categoria FROM categorias_aprendidas WHERE user_email=%s ORDER BY id',
                (user_email,)).fetchall()
            historico = conn.execute('''
                SELECT descricao, categoria_final, receita, COUNT(*) AS vezes FROM despesas_mensais
                WHERE user_email=%s AND descricao IS NOT NULL AND categoria_final IS NOT NULL
                GROUP BY descricao, categoria_final, receita
            ''', (user_email,)).fetchall()
            despesas = conn.execute(
                'SELECT despesa FROM cad_despesas WHERE user_email=%s', (user_email,)).fetchall()
            receitas = conn.execute(
                'SELECT descricao FROM cad_receitas WHERE user_email=%s', (user_email,)).fetchall()
        finally:
            conn.close()
        return cls(
            [(r['padrao_descricao'], r['categoria']) for r in regras],
            [(h['descricao'], h['categoria_final'], h['receita'], h['vezes']) for h in historico],
            [d['despesa'] for d in despesas],
            [r['descricao'] for r in receitas],
        )

    def classificar(self, descricao, receita=False):
        receita = bool(receita)
        desc = _normalizar(descricao)
        if not desc:
            return self._resposta('nenhuma')

        regra = self._regras.get(desc)
        if self._valida(regra, receita):
            return self._resposta('correcao', regra)

        iguais = self._historico.get((desc, receita))
        if iguais:
            categoria, vezes = iguais.most_common(1)[0]
            if vezes / sum(iguais.values()) >= LIMIAR_HISTORICO:
                return self._resposta('historico', categoria)
            return self._resposta('sugestao', sugestao=categoria)

        for padrao, categoria in self._por_tamanho:
            if self._valida(categoria, receita) and padrao.search(desc):
                return self._resposta('correcao', categoria)

        parecida = self._mais_parecida(_palavras(desc), receita)
        return self._resposta('sugestao', sugestao=parecida) if parecida else self._resposta('nenhuma')

    def _mais_parecida(self, palavras, receita):
        melhor, pontos = None, (0.0, 0)
        for chave, outras in self._palavras.items():
            if chave[1] != receita:
                continue
            categoria, vezes = self._historico[chave].most_common(1)[0]
            candidato = (_semelhanca(palavras, outras), vezes)
            if candidato[0] >= LIMIAR_SEMELHANCA and candidato > pontos:
                melhor, pontos = categoria, candidato
        return melhor

    @staticmethod
    def _resposta(origem, categoria=NAO_CATEGORIZADO, sugestao=None):
        return {'categoria': categoria, 'origem': origem, 'sugestao': sugestao}
