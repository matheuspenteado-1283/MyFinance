# Moeda certa e categorias pelo histórico: plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Entregas 0 e 1 do agente Hermes: isolar os dados entre usuários, gravar cada lançamento na sua moeda e categorizar pelo histórico do próprio usuário.

**Architecture:** O leitor de extratos passa a devolver só factos (data, descrição, valor, moeda ou `None`). Um passo seguinte, no `/upload`, aplica a moeda da conta, o câmbio e a categoria. A tela mostra a origem de cada categoria e pergunta a moeda que faltar.

**Tech Stack:** Python 3.11, Flask, psycopg2, pandas, pdfplumber, `templates/index.html` (JS puro + TomSelect), pytest com PostgreSQL local.

**Spec:** `docs/superpowers/specs/2026-12-30-agente-hermes-design.md` (secções 4.1, 4.2 e Entregas 0 e 1)

## Global Constraints

- O valor, a divisão e a gravação ficam na moeda da despesa. `valor_eur` é auxiliar, só para totais.
- Sem moeda identificada, o app pergunta. Nenhum valor por omissão, em nenhum caminho.
- Falha de cotação nunca gera um valor em EUR: `cambio` e `valor_eur` ficam `None`.
- Sem classificação segura: `'Não Categorizado'` com sugestão. Só vira categoria quando o usuário confirma.
- Só são aceites categorias da lista do próprio usuário (`cad_despesas` ou `cad_receitas`).
- Histórico só vale se pelo menos 80% dos lançamentos iguais tiverem a mesma categoria.
- Migrações só aditivas (`ADD COLUMN IF NOT EXISTS`, `CREATE TABLE IF NOT EXISTS`): a versão anterior tem de continuar a funcionar com o banco novo.
- Nada chama o Hermes nestas entregas.

## Review Focus

1. Serviço de cotação fora do ar num extrato de 100 linhas: responde depressa e avisa, sem estourar os 120 s (Tarefa 2).
2. Cabeçalho que cita duas moedas: pergunta em vez de escolher uma (Tarefa 3).
3. Regra ou histórico com uma categoria que o usuário já apagou: fica Não Categorizado, nunca a primeira da lista (Tarefa 4).
4. Regra curta dentro de outra palavra ("uber" em "Uberlândia"): não se aplica (Tarefa 4).
5. `usr1`/`usr2` guardados como texto, com vazios ou "nan": as consolidações não falham (Tarefa 1).

---

### Task 1: Isolamento entre usuários (Entrega 0)

**Files:** Modify `modules/auth/db.py`, `modules/auth/routes.py`, `modules/extratos/db.py`, `modules/extratos/routes.py`, `modules/despesas_mensais/db.py`, `modules/dashboard/db.py` (`get_annual_report`), `templates/index.html` (`openDmConsolidacao`). Create `tests/conftest.py`, `tests/test_isolamento.py`.

**Interfaces:**
- Produces: fixtures `app`, `db`, `cliente(email)`; `confirmar_importacao(importacao_id, user_email) -> dict | None`; `descartar_importacao(importacao_id, user_email) -> bool`; coluna `despesas_anuais.moeda`.

- [ ] Testes com os usuários `a@t.pt` e `b@t.pt`:
  - `test_limpar_dados_so_apaga_os_proprios`: depois de A limpar, as regras de B continuam.
  - `test_trocar_email_leva_tudo`: todas as tabelas com `user_email` ficam sem linhas do e-mail antigo. A lista é obtida de `information_schema`, para apanhar tabelas futuras.
  - `test_confirmar_e_descartar_de_outro_usuario_da_404`: o estado da importação não muda e a receita não é promovida.
  - `test_consolidacao_nao_multiplica`: A e B têm "Mercado" em `cad_despesas`; o total de A é 100, não 200. Repete com `usr1` igual a `''` e `'nan'`.
  - `test_anual_separa_moedas`: 100 EUR e 100 BRL na mesma categoria geram duas linhas.
  - `test_rota_fix_email_migration_nao_existe`: 404.
- [ ] Ver falhar, implementar, ver passar, commit.

### Task 2: Cotação que falha sem inventar

**Files:** Modify `exchange_api.py`, `app.py`, `modules/receitas_mensais/routes.py`, `modules/reservas/db.py`. Create `tests/test_cotacao.py`.

**Interfaces:**
- Produces: `class CotacaoIndisponivel(Exception)`; `get_exchange_rate(date_str, from_currency, to_currency='EUR') -> float`, que lança em vez de devolver 1.0; `cotacao_ou_none(date_str, from_currency, to_currency='EUR') -> float | None`.

- [ ] Testes: falha de rede lança; data inválida lança; EUR→EUR é 1.0 sem rede; depois de uma falha de rede, as chamadas seguintes durante 60 s falham sem nova ligação (contar pedidos: 100 chamadas, no máximo 3); `/api/cotacao` devolve 503 com `error`; gravar uma reserva sem cotação devolve 503 e não grava; `get_resumo` sem cotação responde com `incompleto: True`.
- [ ] Ver falhar, implementar, ver passar, commit.

### Task 3: Moeda do lançamento

**Files:** Create `modules/extratos/moeda.py`, `tests/test_moeda.py`. Modify `modules/extratos/parser.py`, `modules/cadastros/db/contas.py`, `modules/cadastros/routes.py`, `modules/despesas_mensais/routes.py`.

**Interfaces:**
- Produces: `normalizar(valor) -> str | None`; `detectar_em_texto(texto) -> str | None` (duas moedas diferentes sem uma declaração explícita dão `None`); `aplicar_moeda_e_cambio(transacoes, moeda_conta=None) -> None`, que preenche `moeda`, `cambio` e `valor_eur`; `get_moeda_conta(user_email, descricao) -> str | None`; `cad_contas.moeda`.
- O leitor deixa de chamar `get_exchange_rate` e `guess_category`. Devolve `moeda` ou `None`, `cambio=None`, `valor_eur=None` e `categoria='Não Categorizado'`.

- [ ] Testes: símbolo na linha vence o cabeçalho; o cabeçalho vence a conta; sem nada, `None`; nome do arquivo `br_itau.csv` com coluna EUR fica EUR; débito/crédito sem moeda fica `None`; OFX lê `CURDEF`; importação de contas por planilha conserva a moeda já registada; `/api/despesas_mensais/upload` mantém USD como USD, lê a coluna de moeda da Revolut e deixa o EUR vazio sem cotação.
- [ ] Ver falhar, implementar, ver passar, commit.

### Task 4: Categorização pelo histórico

**Files:** Create `modules/extratos/categorizer.py`, `tests/test_categorizer.py`. Modify `modules/extratos/db.py` (remove `guess_category`).

**Interfaces:**
- Produces: `NAO_CATEGORIZADO`; `class Categorizador(regras, historico, categorias_despesa, categorias_receita)` com `classificar(descricao, receita=False) -> {'categoria', 'origem', 'sugestao'}`; `Categorizador.do_usuario(user_email)`, que faz uma ligação ao banco; `origem` em `correcao | historico | sugestao | nenhuma`.

- [ ] Testes: regra igual vence histórico; regra mais longa vence; "uber" não casa com "uberlandia"; 4 em 5 iguais aplica e 3 em 5 só sugere; categoria apagada é ignorada; descrição parecida só sugere; transferência com número diferente não sugere; categoria de receita não entra em despesa; dados de outro usuário nunca aparecem.
- [ ] Ver falhar, implementar, ver passar, commit.

### Task 5: Importação, medição e gravação no servidor

**Files:** Modify `modules/extratos/routes.py`, `modules/extratos/db.py`, `modules/despesas_mensais/routes.py`, `modules/despesas_mensais/db.py`. Create `tests/test_importacao.py`.

**Interfaces:**
- Consumes: `aplicar_moeda_e_cambio`, `get_moeda_conta`, `Categorizador.do_usuario`.
- Produces: `POST /upload` aceita `conta_bancaria` e devolve `transactions[*].{moeda,cambio,valor_eur,categoria,origem,sugestao}` e `medicao_id`; `POST /extratos/cotacoes` `{itens:[{data,moeda}]}` → `{cotacoes:[float|null]}`; `POST /extratos/medicoes/<id>` `{confirmadas,corrigidas,nao_categorizadas}`; `GET /api/despesas_mensais/sem_cotacao` → `{total}`; `POST /api/despesas_mensais/recalcular_eur` → `{atualizados,restantes}`; tabela `categorizacao_medicoes`. `POST /api/despesas_mensais/batch` recusa linhas sem moeda (400) e não grava nada.

- [ ] Testes de ponta a ponta com um CSV: lançamento repetido chega com a categoria do histórico; BRL é gravado em BRL; sem moeda chega `None` e a gravação é recusada; sem cotação grava com `valor_eur` vazio e o recálculo preenche; a medição de A não é alterada por B.
- [ ] Ver falhar, implementar, ver passar, commit.

### Task 6: Tela de revisão

**Files:** Modify `templates/index.html`. Create `tests/e2e/revisao.js` (Playwright, sem rede).

- [ ] Painel com contagem por origem e "Confirmar N sugestões"; filtro "Precisam de você"; coluna "Origem" com sugestão e Confirmar; moeda em falta com EUR, BRL e outras, por linha ou para o extrato todo, e opção de a guardar na conta; gravação bloqueada enquanto faltar moeda; subtotais por moeda; campo Moeda no cadastro de contas; aviso e "Recalcular" para lançamentos sem equivalente em EUR em Despesas Mensais e no Dashboard; descrições do extrato escapadas.
- [ ] Teste no navegador, no computador e no celular; correr todos os testes; commit e push.
