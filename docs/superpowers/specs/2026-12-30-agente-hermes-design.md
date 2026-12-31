# Agente de conversão e categorização (Hermes) no MyFinance

**Data:** 2026-12-30
**Estado:** aprovado pelo Matheus em 2026-12-30
**Módulos:** `modules/extratos`, `modules/auth`, novo `modules/hermes`

## 1. Objetivo

Cada usuário envia o extrato e recebe os lançamentos lidos na moeda certa e já categorizados, com base
no que ele próprio lançou. O agente continua na VPS, no Hermes, e a skill dele melhora com o uso.

**Sucesso é:**

- Cada vez menos lançamentos "Não Categorizado" e menos correções à mão, mês a mês.
- A skill no Hermes ganha versões novas a partir de correções reais dos usuários.
- Nenhum lançamento, categoria ou regra de um usuário aparece para outro.

**Falha, mesmo que funcione tecnicamente:**

- Um lançamento gravado na conta errada.
- Um valor gravado na moeda errada, ou convertido com um câmbio inventado.
- Nome de pessoa, IBAN, valor ou saldo enviado ao agente.
- A importação de extratos parar porque a VPS caiu.

**Fora deste plano:** o reset de senha por e-mail, "Alterar senha" e Open Banking.

## 2. Decisões

| # | Decisão | De quem |
|---|---|---|
| D1 | O agente fica na VPS, no Hermes, para continuar a aprender | Matheus |
| D2 | Só a descrição limpa do lançamento sai do app | Matheus |
| D3 | Os lançamentos são gravados diretamente no banco, como o agente faz hoje | Matheus |
| D4 | O lançamento fica na moeda da despesa; não se converte sempre para EUR | Matheus |
| D5 | Sem classificação segura fica "Não Categorizado", com uma sugestão para o usuário confirmar | Matheus |
| D6 | Quem executa a gravação é o MyFinance, não o Hermes | Proposta |
| D7 | O que é de cada usuário fica no banco do MyFinance; o que é geral fica na skill | Proposta |
| D8 | Mudanças na skill esperam a aprovação do Matheus | Proposta |
| D9 | Categorização primeiro, conversão depois | Proposta |

**Porquê de D6.** O agente recebe texto vindo de extratos, que são conteúdo de terceiros. Se ele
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
  | extrato  -->  1. lê o arquivo e identifica a moeda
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
4. **Sem resposta segura:** a categoria gravada é "Não Categorizado", com uma sugestão ao lado.

O Hermes devolve, por lançamento, uma categoria, a confiança e até 2 alternativas:

| Situação | Categoria | O que o usuário vê |
|---|---|---|
| Origem 1 ou 2 | Preenchida | Origem "Seu histórico" |
| Hermes com confiança alta | Preenchida | "Agente · confirmar" |
| Hermes sem confiança suficiente | **Não Categorizado** | "Sugestão: Transporte?" com o botão Confirmar |
| Não enviado ao Hermes (transferências) | **Não Categorizado** | Sugestão tirada do lançamento mais parecido no histórico dele, se houver |

Uma sugestão só vira categoria quando o usuário confirma. Se ele gravar sem confirmar, o lançamento
fica "Não Categorizado". Confirmar ou escolher outra conta como correção e é lembrado na próxima vez.
O limite de confiança é afinado com o conjunto de avaliação da secção 5.

O app só aceita uma categoria que exista na lista do próprio usuário (`cad_despesas` ou
`cad_receitas`). Qualquer outra resposta do agente é descartada.

### 4.2 O que o usuário vê

```text
Data   Descrição         Valor          Categoria          Origem
03/12  Continente        EUR   -45,20   Supermercado       Seu histórico
04/12  Drogasil          BRL   -62,90   Saúde              Agente · confirmar
05/12  Viva Aveiro       EUR   -18,00   Não Categorizado   Sugestão: Transporte?  [Confirmar]
06/12  TRF 88231         BRL  -300,00   Não Categorizado   Escolha você
```

#### 4.2.1 Moeda

O valor, a divisão entre pagadores e a gravação ficam na **moeda da despesa**. A moeda é identificada
nesta ordem:

1. Coluna de moeda ou símbolo no próprio lançamento.
2. Moeda declarada no extrato (cabeçalho, OFX, CAMT).
3. Moeda da conta bancária escolhida (campo novo e opcional no cadastro de contas).
4. Hermes, só com a amostra mascarada do formato, que mantém os símbolos. O usuário confirma.
5. Sem resposta, o app **pergunta**. Não assume nenhuma moeda.

Numa compra no estrangeiro, vale a moeda em que o banco cobrou.

**Equivalente em EUR.** O painel, o budget e os relatórios somam hoje a coluna `valor_eur`. O app continua
a calculá-la como informação auxiliar, só para esses totais. Não substitui o valor da despesa e, na
revisão, só aparece quando a moeda não é EUR. Se a cotação falhar, o campo fica vazio, com aviso, e pode
ser recalculado depois. Um total que dependa dele mostra que está incompleto.

#### 4.2.3 Leitura de extratos pelo agente

Pedido do Matheus em 2026-12-30: nenhuma regra fixa deve impedir a leitura de um extrato. O agente aprende o formato e
passa-o para o formato do MyFinance.

- `abrir.py` chega às células ou às linhas de texto, pelo conteúdo do arquivo e não pela extensão. Não interpreta nada.
- `mascara.py` troca letras por X e algarismos por 9. Só passam em claro palavras de uma lista fechada de termos de extrato.
- `agente.py` mostra essa amostra ao Hermes, que diz onde está cada coisa. Uma indicação que não serve volta para ele uma
  vez, com o motivo. O que ele indica fica guardado por usuário e conta (`extrato_receitas`, origem `agente`), sem dados.
- `converter.py` copia datas, descrições e valores do arquivo original. O saldo de cada linha confirma ou corrige os sinais.
- **Fotos e PDF digitalizados** não se podem mascarar. Com autorização do Matheus ("mande para ele sem mascarar"), seguem
  inteiros para o Hermes, que transcreve. A SID avisa sempre para conferir os valores.
- Se o agente não responder, usa-se a leitura antiga (`parser.py`), com aviso. Se nem ela ler, a SID diz o motivo.
- "Ler de novo" esquece o que foi aprendido para aquele formato e volta a perguntar ao agente.
- Tudo o que a SID lança ou grava leva `SID-DDMMAA` nos comentários, com o dia da gravação.

#### 4.2.2 Chat da SID

Pedido do Matheus em 2026-12-30: o agente é um chat, a **SID**, aberto pelo símbolo dela no canto da tela
(`modules/sid`, `static/js/sid.js`). O usuário anexa o extrato, a SID lê, converte e categoriza com o histórico
dele, e depois faz as correções em massa que ele pedir por escrito.

- **Só altera com autorização (regra do Matheus):** a SID pergunta, mostra o que vai mudar e só avança depois do sim, no
  botão ou por escrito. Vale para corrigir, retirar, confirmar sugestões, lançar, gravar e desfazer, também no extrato
  aberto. Um "sim, mas..." é um pedido novo, não uma autorização. `/api/sid/mensagem` nunca escreve no banco, e as rotas
  que escrevem recusam pedidos sem `confirmado`. O Hermes não tem acesso a nenhuma delas.
- O extrato em curso é o mesmo da tela de revisão.
- **O agente trabalha com os dados (decisão do Matheus em 2026-12-31, "Autorizo ver os dados").** Até aí o Hermes só
  traduzia uma frase solta, sem ver nada, e falhava em pedidos correntes. Agora conversa e usa ferramentas:
  - `modules/sid/agente.py`: o Hermes responde com texto, que é a resposta ao usuário, ou com
    `{"ferramenta": ..., "args": ...}`. O app executa, devolve o resultado e repete, até 20 passos por pedido. Um pedido
    comprido parte-se em várias idas ao servidor, porque o Cloudflare corta aos 100 segundos.
  - `ferramentas.py`: `consultar`, `resumo` (as contas das telas), `propor`, `cruzar_planilha`, `gravar_extrato` e `desfazer`.
  - `tabelas.py`: as áreas, os campos que o agente conhece e o que cada tela calcula sozinha (EUR, divisão, período).
    O que não está nessa lista não existe para ele. Todo o acesso é filtrado pelo usuário da sessão.
  - `conversas.py`: a conversa e a proposta à espera (`sid_conversas`, apagadas ao limpar ou após 7 dias sem uso) e o
    registo para desfazer (`sid_operacoes`).
- Insere, altera e apaga em todas as áreas, também descrição, data e valor. As contas não se apagam pelo chat, porque
  guardam dados de acesso.
- **Nada muda sem confirmação:** o agente só propõe. O antes e o depois mostrados saem dos dados que vão ser gravados, e não
  do texto dele. `/api/sid/confirmar` grava só essa proposta, uma vez, numa transação. Uma linha que tenha mudado entretanto
  fica como está. Uma mensagem nova anula a proposta anterior. Desfazer não mexe no que mudou depois.
- **Ajuste por planilha:** a planilha fica na conversa. O agente indica as colunas e a chave, e é o app que compara todas as
  linhas e prepara as diferenças. As que não existem, se repetem ou não se leem são ditas ao usuário.
- Quando o Hermes falha, a SID diz o motivo. Se for o modelo de IA a falhar, o Hermes responde na mesma 200, com
  `finish_reason: error` e o erro no lugar da resposta: o app trata isso como falha. Os pedidos simples resolvem-se no app (`comandos.py`), com a mesma confirmação.
- `gunicorn.conf.py` dá 4 fios a cada processo, para um pedido ao agente não parar o app para os outros.
- **Por fazer (Entrega 2):** o Hermes sugerir a categoria do que o histórico não resolve.

### 4.3 Gravação direta

- **Início:** o usuário confere a tabela e grava com um clique, como hoje.
- **Entrega 3:** opção por usuário, desligada de início, "gravar direto o que já confirmei antes".
  Só vale para as origens 1 e 2, com conta bancária escolhida e data e moeda reconhecidas.
  Sugestões do Hermes passam sempre pela revisão.
- Cada importação automática pode ser desfeita com um clique.

### 4.4 O que sai do app

Há três canais, com regras diferentes:

- **Conversa com a SID** (`modules/sid/sigilo.py`): segue o que cada pedido precisar, ou seja, descrições, valores, datas,
  categorias, comentários, nomes de contas e de pessoas, e as planilhas anexadas. Autorizado pelo Matheus em 2026-12-31, e vale
  para todos os usuários do app. E-mails, IBAN e números de conta ou cartão seguem como um código (`[oculto-1]`), que o app
  troca de volta. Senhas, dados de acesso, agência e número das contas nunca são lidos, e se aparecerem noutro texto são tapados.
- **Leitura de extratos** (4.2.3): amostra mascarada, ou a imagem inteira.
- **Sugestão de categorias** (Entrega 2, por fazer): a tabela e as regras seguintes.

O que segue passa pelo Hermes da VPS e pelo fornecedor do modelo configurado nele, e pode ficar no histórico dos dois.

| Sai | Nunca sai |
|---|---|
| Descrição limpa, por exemplo "CONTINENTE PALMELA" | E-mail ou identificação do usuário |
| Lista de categorias do usuário | Valor, saldo, data, conta bancária |
| Se é despesa ou receita | Nome de pessoa, IBAN, NIF, CPF, cartão, telefone |
| Amostra mascarada do formato, com símbolos de moeda (só na conversão) | O extrato em Excel, CSV ou PDF com texto |
| Fotos e PDF digitalizados, inteiros (autorizado pelo Matheus em 2026-12-30) | |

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

A VPS tem o Hermes **0.22.5** em Docker, com 13 perfis. O agente da SID é o perfil `myfinance-sid`, copiado do
`myfinance-extrator`, que continua igual. `deploy/hermes/configurar-sid.sh` cria-o com os limites abaixo e foi
testado na imagem oficial v0.22.5. `deploy/hermes/publicar-sid.sh` publica por HTTPS só o caminho de conversa desse
perfil, no Traefik e no endereço que o Hermes já tem na VPS. `deploy/hermes/modelo-sid.sh` troca o modelo de IA do perfil e
confirma que ele responde; sem indicar um, experimenta os que os outros perfis usam no mesmo fornecedor.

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
- [ ] A consolidação por tipo de despesa cruza as categorias de todos os usuários
      (`get_consolidacao_tipo_despesa`). Quando dois têm a mesma categoria, os totais saem multiplicados.
- [ ] O total anual soma valores de moedas diferentes (`consolidar_despesas_anuais`).
- [ ] Remover `/api/fix_email_migration`, que deixa um usuário logado tomar os cadastros de outro.

**Pronto quando:** testes com dois usuários mostram que um não altera nem apaga nada do outro.

### Entrega 1: moeda certa e categorias com os dados do próprio usuário

Não depende da VPS.

- [ ] Novo `modules/extratos/categorizer.py` com as origens 1 e 2, a carregar as regras uma vez por
      importação. Hoje é aberta uma ligação ao banco por lançamento.
- [ ] Correspondência previsível: igual primeiro; depois a regra mais longa contida na descrição.
      Hoje ganha a primeira que o banco devolver.
- [ ] Coluna "Origem" na revisão, com sugestão e botão Confirmar para os "Não Categorizado".
- [ ] Moeda pela ordem da secção 4.2.1. Hoje, sem indicação, o app assume BRL no leitor de planilhas, e o
      nome do arquivo pode sobrepor-se à moeda que está no extrato.
- [ ] Moeda no cadastro de contas bancárias.
- [ ] Falha de cotação deixa de valer 1,0 (`exchange_api.py`). Hoje, sem resposta do serviço, R$ 100 viram
      € 100 sem aviso.
- [ ] Medição: por importação, quantos lançamentos cada origem resolveu e quantos foram corrigidos.

**Pronto quando:** um lançamento repetido chega com a categoria do histórico; um extrato em BRL é gravado em
BRL; um extrato sem moeda pergunta em vez de assumir; e uma falha de cotação nunca gera um valor em EUR.

### Entrega 2: ligar o Hermes

- [ ] VPS preparada conforme a secção 6.
- [ ] Skill adaptada: recebe descrições e categorias e devolve categoria e confiança, sem gravar.
- [ ] `modules/hermes/client.py`: uma chamada por lote, limite de 45 s, sem repetição automática.
- [ ] `modules/hermes/sanitizer.py`, com testes que falham se passar IBAN, NIF, CPF, e-mail, número longo,
      transferência ou nome registado.
- [ ] `POST /extratos/categorizar`, chamado pela tela depois de a tabela aparecer.
- [ ] Confiança baixa mantém "Não Categorizado" e mostra a sugestão para confirmar.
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

A versão nova da conversão existe e passa nos 10 testes, mas a tela não a usa. Falta-lhe identificar
a moeda (assume EUR ou BRL), calcular o equivalente em EUR, categorizar e gravar.

- [ ] Completar a moeda, o equivalente em EUR, a categoria e a gravação no fluxo novo (`/extratos/importar`).
- [x] O Hermes identifica as colunas de um formato novo, só com a amostra mascarada (ver 4.2.3).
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
