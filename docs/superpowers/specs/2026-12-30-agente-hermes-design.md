# Agente de conversão e categorização (Hermes) no MyFinance

**Data:** 2026-12-30
**Estado:** proposta, aguardando aprovação do Matheus
**Módulos:** `modules/extratos`, `modules/auth`, novo `modules/hermes`

## 1. Objetivo

Cada usuário envia o extrato e recebe os lançamentos convertidos e já categorizados, com base
no que ele próprio lançou. O agente continua na VPS, no Hermes, e a skill dele melhora com o uso.

**Sucesso é:**

- Cada vez menos lançamentos "Não Categorizado" e menos correções à mão, mês a mês.
- A skill no Hermes ganha versões novas a partir de correções reais dos usuários.
- Nenhum lançamento, categoria ou regra de um usuário aparece para outro.

**Falha, mesmo que funcione tecnicamente:**

- Um lançamento gravado na conta errada.
- Nome de pessoa, IBAN, valor ou saldo enviado ao agente.
- A importação de extratos parar porque a VPS caiu.

**Fora deste plano:** o reset de senha por e-mail, "Alterar senha" e Open Banking.

## 2. Decisões

| # | Decisão | De quem |
|---|---|---|
| D1 | O agente fica na VPS, no Hermes, para continuar a aprender | Matheus |
| D2 | Só a descrição limpa do lançamento sai do app | Matheus |
| D3 | Os lançamentos são gravados diretamente no banco, como o agente faz hoje | Matheus |
| D4 | Quem executa a gravação é o MyFinance, não o Hermes | Proposta |
| D5 | O que é de cada usuário fica no banco do MyFinance; o que é geral fica na skill | Proposta |
| D6 | Mudanças na skill esperam a aprovação do Matheus | Proposta |
| D7 | Categorização primeiro, conversão depois | Proposta |

**Porquê de D4.** O agente recebe texto vindo de extratos, que são conteúdo de terceiros. Se ele
tivesse a senha do banco, um erro ou uma descrição maliciosa poderia afetar as contas de todos.
O app já sabe quem está logado e já evita duplicados ao gravar.

## 3. Abordagens consideradas

| Abordagem | A favor | Contra |
|---|---|---|
| **A. Hermes decide, MyFinance grava** (recomendada) | A skill aprende; cada gravação cai na conta logada; se a VPS cair, a importação continua | É preciso adaptar o agente para responder em vez de gravar |
| B. Hermes grava no banco | Mais próximo do que existe hoje | Acesso às contas de todos na VPS; exige um usuário de banco limitado e controle por linha |
| C. Um perfil do Hermes por usuário | Aprendizado individual dentro do Hermes | Um perfil a criar e manter por usuário; as melhorias não chegam aos outros |

## 4. Como funciona

```text
Usuário          MyFinance                                Hermes (VPS)
  | extrato  -->  1. lê o arquivo e converte para EUR
  |               2. aplica correções e histórico DELE
  | <-- tabela    3. mostra a revisão de imediato
  |               4. limpa as descrições que faltam -->  5. usa a skill e devolve
  | <-- sugestões 6. valida e preenche a tabela      <--    categoria + confiança
  | confirma -->  7. grava no banco, na conta logada
  |               8. guarda a correção do usuário
  |               9. envia lições gerais (semanal)  -->  10. propõe melhoria da skill
                                                         11. Matheus aprova
```

A tabela aparece antes da resposta do Hermes (passo 3). O usuário nunca fica à espera da VPS, e
uma chamada lenta não esgota o limite de 120 s do servidor.

### 4.1 Ordem da categorização

1. **Correção do usuário:** descrição igual a uma que ele já corrigiu.
2. **Histórico do usuário:** categoria mais usada por ele para a mesma descrição em
   `despesas_mensais`. Só vale se pelo menos 80% dos lançamentos iguais tiverem essa categoria.
3. **Hermes:** só para o que sobrar.
4. **Sem resposta segura:** fica "Não Categorizado" e destacado.

O app só aceita uma categoria que exista na lista do próprio usuário (`cad_despesas` ou
`cad_receitas`). Qualquer outra resposta do agente é descartada.

### 4.2 O que o usuário vê

```text
Data   Descrição          Valor    Categoria      Origem
03/12  Continente        -45,20    Supermercado   Seu histórico
04/12  Farmácia Central  -12,90    Saúde          Agente · confirmar
05/12  TRF 88231        -300,00    ?              Escolha você
```

### 4.3 Gravação direta

- **Início:** o usuário confere a tabela e grava com um clique, como hoje.
- **Entrega 3:** opção por usuário, desligada de início, "gravar direto o que já confirmei antes".
  Só vale para as origens 1 e 2, com conta bancária escolhida e data reconhecida.
  Sugestões do Hermes passam sempre pela revisão.
- Cada importação automática pode ser desfeita com um clique.

### 4.4 O que sai do app

| Sai | Nunca sai |
|---|---|
| Descrição limpa, por exemplo "CONTINENTE PALMELA" | E-mail ou identificação do usuário |
| Lista de categorias do usuário | Valor, saldo, data, conta bancária |
| Se é despesa ou receita | Nome de pessoa, IBAN, NIF, CPF, cartão, telefone |
| Amostra mascarada do formato (só na conversão) | O extrato |

Regras da limpeza:

- Transferências, MB WAY e PIX **não são enviados**, porque costumam trazer nomes de pessoas.
  Só as origens 1 e 2 os categorizam.
- Sequências de 4 ou mais dígitos, e-mails, IBAN, NIF e CPF são removidos.
- Nomes registados em `cad_usuarios` são removidos das descrições. Categorias que contenham um
  desses nomes seguem com um rótulo neutro ("Categoria 7"), que o app traduz na volta.
- Se sobrar menos de 3 letras, o lançamento não é enviado.

**Limite conhecido:** nenhum filtro reconhece todos os nomes. Um profissional liberal que apareça só
pelo nome numa compra pode passar. As descrições limpas também ficam no histórico do Hermes e chegam
ao fornecedor do modelo configurado nele.

## 5. Aprendizado

Há dois aprendizados separados:

| | Do usuário | Da skill |
|---|---|---|
| Onde fica | Banco do MyFinance | Hermes |
| Exemplo | "Para mim, Decathlon é Presentes" | "Decathlon é uma loja de desporto" |
| Quem vê | Só ele | Vale para todos |
| Quando muda | Na hora da correção | No ciclo semanal, com aprovação |

**Porque é preciso um ciclo próprio.** No Hermes 0.19.0, a revisão automática da skill só dispara após
10 etapas de trabalho (`skills.creation_nudge_interval`), e cada chamada pela API cria um agente novo
com esse contador a zero. Uma categorização curta nunca chega lá. **Só ligar o app ao agente não faria
a skill evoluir.** Além disso, a memória interna do Hermes é por perfil, comum a todos os que chamam.

O ciclo:

1. O MyFinance junta as correções em que o usuário trocou a sugestão do Hermes.
2. Só vira lição geral o que **pelo menos 2 usuários** corrigiram no mesmo sentido, ou o que o Matheus
   marcar. Assim o hábito de uma pessoa não vira regra para as outras.
3. Uma vez por semana, o app envia essas lições, sem identificação, e pede ao agente que melhore a skill.
4. Com `skills.write_approval: true`, a mudança fica pendente. O Matheus revê com `/skills diff` e decide
   com `/skills approve` ou `/skills reject`.
5. Antes de aprovar, corre-se um conjunto fixo de cerca de 50 descrições com a resposta esperada. Se a
   versão nova acertar menos, é rejeitada.

## 6. Preparação da VPS

Conferido no código do Hermes **0.19.0**. A primeira tarefa é ver a versão instalada.

- Perfil próprio para o MyFinance, separado dos outros agentes da VPS.
- API ligada: `API_SERVER_ENABLED=true` e `API_SERVER_KEY` longa e aleatória.
- API só em `127.0.0.1:8642`, publicada por HTTPS atrás de um proxy (Caddy ou Nginx).
- **Ferramentas limitadas a `skills`** em `platform_toolsets.api_server`. Por padrão, a API dá ao agente
  terminal, ficheiros, navegador e pesquisa no histórico de todas as sessões.
- Memória interna desligada neste perfil, para nada passar de um usuário para outro.
- `skills.write_approval: true`.
- A senha do banco sai deste perfil quando a Entrega 2 estiver validada.
- Cópia de segurança da skill atual antes de qualquer mudança.

No Render: `HERMES_URL`, `HERMES_API_KEY` e `HERMES_ENABLED`. As chaves nunca passam pelo chat nem pelo Git.

## 7. Entregas

Cada entrega é um PR, funciona sozinha e pode ser desligada sem desfazer as outras.

### Entrega 0: proteger o que já existe

Problemas encontrados no código que comprometem o aprendizado ou a separação entre usuários:

- [ ] "Limpar dados" de um usuário apaga as regras de categoria **de todos** (`modules/auth/db.py`,
      `limpar_dados_usuario`). Passa a apagar só as dele.
- [ ] Trocar o e-mail da conta perde as regras aprendidas (`change_user_email` não inclui
      `categorias_aprendidas` nem `extrato_importacoes`).
- [ ] Confirmar ou descartar uma importação não verifica o dono
      (`/extratos/importacoes/<id>/confirmar` e `/descartar`).
- [ ] Remover `/api/fix_email_migration`, que deixa um usuário logado tomar os cadastros de outro.

**Pronto quando:** testes com dois usuários mostram que um não altera nem apaga nada do outro.

### Entrega 1: categorizar com os dados do próprio usuário

Não depende da VPS.

- [ ] Novo `modules/extratos/categorizer.py` com as origens 1 e 2, a carregar as regras uma vez por
      importação. Hoje é aberta uma ligação ao banco por lançamento.
- [ ] Correspondência previsível: igual primeiro; depois a regra mais longa contida na descrição.
      Hoje ganha a primeira que o banco devolver.
- [ ] Coluna "Origem" na revisão.
- [ ] Medição: por importação, quantos lançamentos cada origem resolveu e quantos foram corrigidos.

**Pronto quando:** um lançamento repetido chega com a categoria do histórico, e os números ficam registados.

### Entrega 2: ligar o Hermes

- [ ] VPS preparada conforme a secção 6.
- [ ] Skill adaptada: recebe descrições e categorias e devolve categoria e confiança, sem gravar.
- [ ] `modules/hermes/client.py`: uma chamada por lote, limite de 45 s, sem repetição automática.
- [ ] `modules/hermes/sanitizer.py`, com testes que falham se passar IBAN, NIF, CPF, e-mail, número longo,
      transferência ou nome registado.
- [ ] `POST /extratos/categorizar`, chamado pela tela depois de a tabela aparecer.
- [ ] Validação da resposta: formato certo, categoria da lista do usuário e só para linhas pedidas.
- [ ] Tabela `categorizacao_eventos`: sugestão, escolha final e versão da skill, por usuário.
- [ ] Limite diário por usuário, para controlar o custo.

**Pronto quando:** com a VPS desligada, a importação funciona igual e só faltam as sugestões; e o tráfego
capturado num teste não contém nada da coluna "Nunca sai".

### Entrega 3: aprendizado e gravação direta

- [ ] Envio semanal das lições, com o critério de 2 usuários.
- [ ] Conjunto de avaliação de cerca de 50 descrições e comando para o correr.
- [ ] Opção "gravar direto o que já confirmei antes", com desfazer.

**Pronto quando:** uma correção feita por 2 usuários gera uma proposta de mudança na skill e, depois de
aprovada, um terceiro usuário recebe a sugestão certa.

### Entrega 4: conversão de bancos desconhecidos

A versão nova da conversão existe e passa nos 10 testes, mas a tela não a usa. Falta-lhe converter para
EUR, categorizar e gravar.

- [ ] Completar o câmbio, a categoria e a gravação no fluxo novo (`/extratos/importar`).
- [ ] O Hermes passa a identificar as colunas de um formato novo, só com a amostra mascarada, no lugar da
      chamada direta em `modules/extratos/induction.py`. O cálculo continua no app.
- [ ] Comparar o fluxo novo com o antigo nos mesmos extratos antes de trocar a tela.
- [ ] Mapeador manual de colunas quando nem o agente reconhecer.

**Pronto quando:** os bancos que hoje funcionam dão o mesmo resultado no fluxo novo, e um formato
desconhecido é importado sem mexer no código.

## 8. Riscos

| Risco | Resposta |
|---|---|
| VPS fora do ar ou lenta | A importação não depende dela; `HERMES_ENABLED` desliga tudo |
| Descrição com instruções escondidas | O agente só tem a ferramenta de skills; o app só aceita categorias da lista; mudanças na skill esperam aprovação |
| Skill piora com o tempo | Aprovação, conjunto de avaliação e cópia da versão anterior |
| Aprendizado errado propagado a todos | Critério de 2 usuários e separação entre regra pessoal e skill |
| Nome de pessoa passa pelo filtro | Transferências nunca saem; limite conhecido na secção 4.4 |
| Versão do Hermes diferente da 0.19.0 | Conferir as opções da secção 6 antes de começar a Entrega 2 |

## 9. O que falta receber

1. O `SKILL.md` do agente, sem chaves. Costuma estar em `~/.hermes/skills/`. Entrega 2.
2. A versão do Hermes (`hermes --version`) e se a VPS tem domínio. Entrega 2.
3. Que modelo o Hermes usa, para saber que fornecedor recebe as descrições. Entrega 2.
4. Extratos de exemplo dos bancos principais, com dados trocados. Entrega 4.

As Entregas 0 e 1 não dependem de nada disto.
