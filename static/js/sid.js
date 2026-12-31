// SID: chat do agente. Lê extratos anexados, responde a perguntas, corrige em massa e lança.
// Só altera dados depois de perguntar e de o usuário confirmar.
// O extrato em curso é o mesmo da tela de revisão (parsedTransactions): o que muda num lado aparece no outro.
(() => {
    const $ = id => document.getElementById(id);
    const botao = $('sidAbrir'), painel = $('sidPainel'), conversa = $('sidConversa');
    const campo = $('sidTexto'), ficheiro = $('sidArquivo'), enviar = $('sidEnviar'), anexar = $('sidAnexar');
    let ocupada = false;
    let arquivos = [];          // à espera de saber a conta
    let pedidoPendente = '';    // texto enviado junto com o anexo
    let desfazer = null;        // () => Promise: repõe a última correção
    let conta = '';
    let ultimoEnvio = null;     // { arquivos, conta, ids }: para ler outra vez se o agente errou
    let perguntou = false;      // a última mensagem da SID espera um sim ou não
    let conversaId = null;      // a conversa guardada no servidor, para o agente se lembrar do que já foi dito
    let falaDoAgente = false;   // a última pergunta é do agente: a resposta escrita vai para ele, e não para um botão

    const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;
    const lancamentos = n => plural(n, 'lançamento', 'lançamentos');
    const porGravar = () => parsedTransactions.filter(t => !t.alreadySaved);
    const semCategoria = t => !t.categoria || t.categoria === NAO_CAT;

    // ── Conversa ─────────────────────────────────────────────────────────────
    function escrever(quem, html, acoes = [], classe = '') {
        // Botões de mensagens antigas já não correspondem ao estado atual.
        conversa.querySelectorAll('.sid-acoes').forEach(a => a.remove());
        const msg = document.createElement('div');
        msg.className = `sid-msg ${quem} ${classe}`;
        msg.innerHTML = html;
        conversa.append(msg);
        if (quem === 'sid') falaDoAgente = false;
        if (quem === 'sid') perguntou = [...msg.querySelectorAll('p')].some(p => /\?(\s|$)/.test(p.textContent.trim()));
        const visiveis = acoes.filter(Boolean);
        if (visiveis.length) {
            const barra = document.createElement('div');
            barra.className = 'sid-acoes';
            visiveis.forEach(([texto, fazer, principal]) => {
                const b = document.createElement('button');
                b.type = 'button';
                b.textContent = texto;
                if (principal) b.className = 'principal';
                b.onclick = () => { if (!ocupada) fazer(); };
                barra.append(b);
            });
            conversa.append(barra);
        }
        conversa.scrollTop = conversa.scrollHeight;
        return msg;
    }
    const dizer = (texto, acoes, classe) => escrever('sid', `<p>${escHtml(texto)}</p>`, acoes, classe);
    const falha = (texto, acoes) => dizer(texto, acoes, 'erro');

    async function trabalhar(texto, tarefa) {
        if (ocupada) return;
        ocupada = enviar.disabled = anexar.disabled = true;
        const espera = escrever('sid', `<span class="sid-pensando">${escHtml(texto)}</span>`);
        try {
            await tarefa(() => espera.remove());
        } catch (e) {
            console.error('[SID]', e);
            espera.remove();
            falha('Não consegui falar com o servidor. Nada foi alterado. Tente de novo.');
        } finally {
            espera.remove();
            ocupada = enviar.disabled = anexar.disabled = false;
        }
    }

    async function pedir(url, corpo) {
        const r = await fetch(url, {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(corpo || {}),
        });
        const dados = await r.json().catch(() => ({}));
        if (r.status === 401) return { error: 'A sua sessão terminou. Entre de novo no MyFinance.' };
        if (!r.ok && !dados.error) throw new Error(`${url}: ${r.status}`);
        return dados;
    }

    function tabela(linhas, comSugestao) {
        return `<table class="sid-lista">${linhas.map(t => `<tr>
            <td>${escHtml(t.descricao)}<small>${escHtml(formatDateBR(t.data) || 'sem data')} · ${
                comSugestao && t.sugestao && semCategoria(t) ? `Sugestão: <b>${escHtml(t.sugestao)}</b>` : escHtml(t.categoria || NAO_CAT)}</small></td>
            <td>${escHtml(t.moeda || '')} ${formatCurrency(t.valor_original)}</td></tr>`).join('')}</table>`;
    }

    // ── Extrato em curso ─────────────────────────────────────────────────────
    function acoesDoExtrato() {
        const linhas = porGravar();
        const sugestoes = linhas.filter(t => semCategoria(t) && t.sugestao).length;
        const semMoeda = linhas.some(t => !t.moeda);
        return [
            ...(semMoeda ? ['EUR', 'BRL', 'USD', 'GBP'].map(m => [m, () => definirMoedaNoChat(m), true]) : []),
            sugestoes && [`Confirmar ${plural(sugestoes, 'sugestão', 'sugestões')}`,
                () => operar({ acao: 'confirmar_sugestoes' }, 'Confirmar sugestões'), !semMoeda],
            linhas.length && !semMoeda && [`Gravar ${lancamentos(linhas.length)}`, gravar, !sugestoes],
            linhas.length && ['Ver tabela', abrirTabela],
            desfazer && ['Desfazer', () => desfazer()],
        ];
    }

    function faltaFazer() {
        const linhas = porGravar();
        const semMoeda = linhas.filter(t => !t.moeda).length;
        const semCat = linhas.filter(semCategoria).length;
        if (semMoeda) return `Não encontrei a moeda de ${lancamentos(semMoeda)}. Qual é?`;
        if (semCat) return `${semCat === 1 ? 'Falta 1' : `Faltam ${semCat}`} por categorizar.`;
        return linhas.length ? 'Está tudo categorizado. Posso gravar?' : '';
    }

    function atualizarTabela() {
        if (tableBody.children.length) renderReviewRows();
    }

    function receber(antigas, novas) {
        const porId = new Map(novas.map(t => [t.id, t]));
        const enviadas = new Set(antigas.map(t => t.id));
        parsedTransactions = parsedTransactions
            .filter(t => !enviadas.has(t.id) || porId.has(t.id))
            .map(t => porId.get(t.id) || t);
        atualizarTabela();
    }

    async function anexarArquivos(lista) {
        // Qualquer formato segue: quem o entende é o agente.
        arquivos = [...lista];
        const peso = arquivos.reduce((s, f) => s + f.size, 0);
        if (peso > 15 * 1024 * 1024) { arquivos = []; return falha('São mais de 15 MB. Envie menos arquivos de cada vez.'); }
        escrever('eu', escHtml(arquivos.map(f => f.name).join('\n')));
        let contas = [];
        try {
            const r = await fetch('/api/cad_contas');
            if (r.ok) window.CONTAS_CACHE = contas = await r.json();
        } catch (e) { /* sem contas: segue sem perguntar */ }
        const nomes = [...new Set(contas.map(c => c.descricao).filter(Boolean))];
        if (!nomes.length) nomes.push('Extrato sem conta');
        dizer('De que conta é este extrato? Se for uma planilha para conferir ou ajustar dados, escolha “Ajustar dados”.', opcoesDeConta(nomes));
    }

    function opcoesDeConta(nomes) {
        const escolher = (nome, texto) => () => { escrever('eu', escHtml(texto)); importar(nome); };
        const semConta = nomes.length === 1 && nomes[0] === 'Extrato sem conta';
        return [...(semConta ? [['É um extrato', escolher('', 'É um extrato')]]
            : [...nomes.map(n => [n, escolher(n, n)]), ['Outra ou não sei', escolher('', 'Outra ou não sei')]]),
            ['Ajustar dados', () => { escrever('eu', 'Ajustar dados'); anexarPlanilha(); }]];
    }

    // Uma planilha para cruzar com o que já está no MyFinance, e não um extrato por lançar.
    function anexarPlanilha() {
        const [arquivo, ...resto] = arquivos;
        arquivos = [];
        if (resto.length) { pedidoPendente = ''; return dizer('Envie uma planilha de cada vez, por favor.', acoesDoExtrato()); }
        const envio = new FormData();
        envio.append('arquivo', arquivo);
        if (conversaId) envio.append('conversa', conversaId);
        return trabalhar('A abrir a planilha...', async pronto => {
            const resposta = await fetch('/api/sid/planilha', { method: 'POST', body: envio });
            const r = await resposta.json().catch(() => ({}));
            pronto();
            const texto = pedidoPendente;
            pedidoPendente = '';
            if (!resposta.ok || !r.conversa) return falha(r.error || r.resposta || 'Não consegui abrir a planilha. Tente de novo.', acoesDoExtrato());
            conversaId = r.conversa;
            if (texto) { ocupada = false; return mandar(texto, true); }
            dizer(`Recebi a planilha, com ${plural(r.linhas, 'linha', 'linhas')}. O que quer que eu faça com ela? Por exemplo: “compara com as despesas de dezembro e corrige os valores” ou “atualiza o planejamento de 2027”.`, acoesDoExtrato());
            falaDoAgente = true;
        });
    }

    function importar(nome, reler = null) {
        conta = nome;
        const envio = new FormData(), enviados = arquivos;
        arquivos.forEach(f => envio.append('files[]', f));
        envio.append('conta_bancaria', nome);
        if (reler) envio.append('reler', '1');
        return trabalhar('O agente está a ler o formato. Pode demorar até um minuto e meio...', async pronto => {
            const r = await fetch('/upload', { method: 'POST', body: envio });
            const dados = await r.json().catch(() => ({}));
            arquivos = [];
            if (!r.ok || !(dados.transactions || []).length) {
                pronto();
                return falha(r.status === 401 ? 'A sua sessão terminou. Entre de novo no MyFinance.'
                    : r.status === 413 ? 'O arquivo é grande demais. O limite é 16 MB.'
                    : dados.error || 'O servidor não respondeu a tempo. Tente de novo.', acoesDoExtrato());
            }
            const novas = dados.transactions;
            novas.forEach(t => {
                t.inicial = { categoria: t.categoria, origem: t.origem, sugestao: t.sugestao };
                t.conta_bancaria = nome;
                // O período é o mês da compra; sem data, o mês atual.
                t.periodo = /^\d{4}-\d{2}/.test(t.data || '') ? t.data.slice(0, 7) : new Date().toISOString().slice(0, 7);
            });
            guardarEdicoesDaRevisao();
            // Uma nova leitura do mesmo arquivo substitui a anterior.
            if (reler) parsedTransactions = parsedTransactions.filter(t => !reler.has(t.id));
            ultimoEnvio = { arquivos: enviados, conta: nome, ids: new Set(novas.map(t => t.id)) };
            const juntou = porGravar().length;
            // Vários extratos na mesma conversa juntam-se até gravar.
            parsedTransactions = [...porGravar(), ...novas];
            reviewMedicaoId = juntou ? null : dados.medicao_id;
            desfazer = null;
            await marcarJaGravados(novas);
            atualizarTabela();
            pronto();
            resumir(novas, juntou, dados);
            if (pedidoPendente) {
                const texto = pedidoPendente;
                pedidoPendente = '';
                ocupada = false;
                await mandar(texto);
            }
        });
    }

    function lerDeNovo() {
        const { arquivos: mesmos, conta: nome, ids } = ultimoEnvio;
        escrever('eu', 'Ler de novo');
        arquivos = mesmos;
        return importar(nome, ids);
    }

    function resumir(novas, juntou, dados = {}) {
        const leituras = dados.leituras || [], falhas = dados.falhas || [];
        const avisos = [
            ...leituras.flatMap(l => l.avisos.map(a => leituras.length > 1 ? `${l.arquivo}: ${a}` : a)),
            ...falhas.map(f => `${f.arquivo} ficou por ler. ${f.motivo}`)];
        const como = { agente: 'O agente aprendeu este formato.', 'formato conhecido': 'Já conhecia este formato.',
            imagem: 'O agente leu a imagem.' };
        const origem = [...new Set(leituras.map(l => como[l.como]).filter(Boolean))].join(' ');
        const vivas = novas.filter(t => !t.alreadySaved);
        const moedas = {};
        vivas.forEach(t => { const m = t.moeda || '?'; moedas[m] = (moedas[m] || 0) + 1; });
        const periodos = [...new Set(vivas.map(t => periodoToBR(t.periodo)))];
        const conhecidas = vivas.filter(t => !semCategoria(t)).length;
        const sugestoes = vivas.filter(t => semCategoria(t) && t.sugestao);
        const nenhuma = vivas.filter(t => semCategoria(t) && !t.sugestao);
        const repetidas = novas.length - vivas.length;
        const semCotacao = vivas.filter(t => t.moeda && t.valor_eur === null).length;
        const itens = [
            conhecidas && `${conhecidas} com a categoria do seu histórico`,
            sugestoes.length && `${sugestoes.length} com sugestão por confirmar`,
            nenhuma.length && `${nenhuma.length} sem categoria`,
            repetidas && `${repetidas} já gravados antes, que ficam de fora`,
            semCotacao && `${semCotacao} sem cotação agora: gravo na moeda original e o valor em EUR recalcula-se depois`,
        ].filter(Boolean);
        const atencao = [...sugestoes, ...nenhuma];
        const detalhe = Object.keys(moedas).filter(m => m !== '?').map(m => Object.keys(moedas).length > 1 ? `${moedas[m]} em ${m}` : `em ${m}`).join(', ');
        escrever('sid', `<p>Li ${lancamentos(novas.length)}${detalhe ? `, ${detalhe}` : ''}.${periodos.length ? ` Período: ${periodos.slice(0, 4).join(', ')}${periodos.length > 4 ? '...' : ''}.` : ''} ${origem}</p>
            ${avisos.length ? `<div class="sid-avisos"><p>Atenção</p><ul>${avisos.map(a => `<li>${escHtml(a)}</li>`).join('')}</ul></div>` : ''}
            <ul>${itens.map(i => `<li>${escHtml(i)}</li>`).join('')}</ul>
            ${atencao.length ? tabela(atencao.slice(0, 5), true) : ''}
            ${atencao.length > 5 ? `<p>E mais ${atencao.length - 5} na tabela.</p>` : ''}
            ${juntou ? `<p>Com o que já tinha por gravar, são ${lancamentos(porGravar().length)}.</p>` : ''}
            <p>${escHtml(faltaFazer())}${atencao.length && vivas.every(t => t.moeda) ? ' Pode dizer-me, por exemplo: “Uber é Transporte”.' : ''}</p>`,
            [...acoesDoExtrato(), ultimoEnvio && ['Ler de novo', lerDeNovo]]);
    }

    async function definirMoedaNoChat(moeda) {
        await operar({ acao: 'alterar', filtro: { sem_moeda: true }, mudar: { moeda } }, moeda);
        const c = (window.CONTAS_CACHE || []).filter(x => x.descricao === conta);
        if (porGravar().some(t => !t.moeda) || c.length !== 1 || c[0].moeda) return;
        dizer(`Quer que eu use sempre ${moeda} quando o extrato da conta ${conta} não disser a moeda?`, [
            ['Sim, lembrar', () => trabalhar('A guardar...', async pronto => {
                const r = await pedir(`/api/cad_contas/${c[0].id}/moeda`, { moeda });
                pronto();
                if (r.error) return falha(r.error, acoesDoExtrato());
                c[0].moeda = moeda;
                dizer(`Combinado. ${faltaFazer()}`, acoesDoExtrato());
            }), true],
            ['Não', () => dizer(faltaFazer(), acoesDoExtrato())],
        ]);
    }

    // ── Pedidos ──────────────────────────────────────────────────────────────
    function operar(operacao, rotulo) {
        escrever('eu', escHtml(rotulo));
        // Chamado só por botões: o clique já é a confirmação.
        return executar({ operacao, confirmado: true });
    }

    function mandar(texto, jaEscrito = false) {
        if (!jaEscrito) escrever('eu', escHtml(texto));
        return executar({ mensagem: texto });
    }

    // Regra do app: a SID pergunta antes de alterar. O sim tanto vale no botão como por escrito,
    // mas só um sim simples: "sim, menos os de novembro" é um pedido novo.
    const SIM = new Set('sim s ok okay pode podes confirmo confirma confirmado confirmar autorizo autorizado claro isso mesmo certo avanca avance segue seguir faz faca fazer por favor'.split(' '));
    const NAO = new Set('nao n quero cancela cancelar cancele deixa deixe esquece esqueca obrigado obrigada para nada'.split(' '));

    function respondeu(texto) {
        const botoes = [...conversa.querySelectorAll('.sid-acoes button')];
        const igual = perguntou && botoes.find(b => semAcentos(b.textContent) === semAcentos(texto));
        if (igual) {
            // Os botões de moeda e de conta já escrevem a escolha na conversa.
            if (/^(lancar|gravar|alterar|retirar|desfazer|cancelar|nao|sim)/.test(semAcentos(texto))) escrever('eu', escHtml(texto));
            igual.click();
            return true;
        }
        if (falaDoAgente) return false;
        const palavras = semAcentos(texto).split(/[^a-z]+/).filter(Boolean);
        if (!palavras.length || /\d/.test(texto)) return false;
        const principais = botoes.filter(b => b.className === 'principal');
        // "pode gravar" responde a um botão "Gravar ..."; a outra pergunta, não.
        const verbo = principais.length === 1 ? semAcentos(principais[0].textContent).split(' ')[0].slice(0, 5) : '';
        const sim = palavras.some(p => p !== 'por' && p !== 'favor')
            && palavras.every(p => SIM.has(p) || (perguntou && verbo.length > 3 && p.startsWith(verbo.slice(0, 4))));
        const nao = !sim && /^(nao|n|cancel|deix|esque)/.test(palavras[0]) && palavras.every(p => NAO.has(p));
        if (!sim && !nao) return false;
        const esperava = perguntou;
        if (!esperava && !botoes.length) return false;
        escrever('eu', escHtml(texto));
        if (!esperava) dizer('Não tenho nada à espera da sua confirmação.', acoesDoExtrato());
        else if (nao) {
            const cancelar = botoes.find(b => /^(Cancelar|Não)$/.test(b.textContent));
            if (cancelar) cancelar.click(); else dizer('Está bem, não mudei nada.', acoesDoExtrato());
        } else if (principais.length === 1) principais[0].click();
        else dizer('Preciso que escolha uma das opções ou escreva o que quer.', acoesDoExtrato());
        return true;
    }
    const semAcentos = t => t.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').trim();

    async function executar(corpo) {
        await trabalhar('A tratar do pedido...', async pronto => {
            guardarEdicoesDaRevisao();
            const antes = porGravar();
            const copia = structuredClone(parsedTransactions);
            const envio = { ...relogio(), lancamentos: antes };
            let r = await pedir('/api/sid/mensagem', { ...corpo, ...envio, conversa: conversaId });
            // Um pedido comprido faz-se por etapas, para o servidor não cortar a meio.
            for (let i = 0; r.continuar && i < 12; i++) {
                conversaId = r.conversa;
                r = await pedir('/api/sid/mensagem', { continuar: true, ...envio, conversa: conversaId });
            }
            pronto();
            if (r.conversa) conversaId = r.conversa;
            if (r.error) return falha(r.error, acoesDoExtrato());
            if (r.agente) return responderComoAgente(r, antes, copia);
            if (r.acao === 'gravar') return proporGravar();
            if (r.acao === 'desfazer') {
                if (desfazer) dizer('Desfaço a última correção?', [['Desfazer', () => desfazer(), true], ['Cancelar', () => dizer('Ficou tudo como estava.', acoesDoExtrato())]]);
                else dizer('Não há nenhuma correção para desfazer.', acoesDoExtrato());
                return;
            }
            if (r.confirmar) return propor(r);
            if (r.consulta) return responder(r);
            if (r.novo) return proporLancamento(r);
            if (r.lancamentos) {
                receber(antes, r.lancamentos);
                desfazer = async () => {
                    parsedTransactions = copia;
                    desfazer = null;
                    atualizarTabela();
                    dizer(`Desfeito. ${faltaFazer()}`, acoesDoExtrato());
                };
                return dizer(`${r.resposta} ${faltaFazer()}`, acoesDoExtrato());
            }
            dizer(r.resposta, acoesDoExtrato());
        });
    }

    // ── Respostas e propostas do agente ──────────────────────────────────────
    // O texto do agente: parágrafos, listas com "- " e **negrito**. Tudo o resto aparece tal como veio.
    function formatar(texto) {
        const linha = t => escHtml(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
        return texto.split(/\n{2,}/).map(bloco => {
            let html = '', itens = [];
            const fecharLista = () => { if (itens.length) html += `<ul>${itens.map(i => `<li>${i}</li>`).join('')}</ul>`; itens = []; };
            for (const l of bloco.split('\n').map(x => x.trim()).filter(Boolean)) {
                const item = l.match(/^[-*•]\s+(.*)/);
                if (item) itens.push(linha(item[1])); else { fecharLista(); html += `<p>${linha(l.replace(/^#+\s*/, ''))}</p>`; }
            }
            fecharLista();
            return html;
        }).join('');
    }

    function mostrarDoInicio(msg) {
        // Resposta comprida: fica à vista o início, e não o fim.
        if (msg.offsetHeight > conversa.clientHeight) conversa.scrollTop += msg.getBoundingClientRect().top - conversa.getBoundingClientRect().top - 8;
    }

    function responderComoAgente(r, antes, copia) {
        if (r.falhou) { falha(r.resposta, acoesDoExtrato()); falaDoAgente = true; return; }
        if (r.acao === 'gravar') { escrever('sid', formatar(r.resposta)); return proporGravar(); }
        if (r.acao === 'desfazer') {
            const repor = desfazer || (r.operacao_id && (() => desfazerOperacao(r.operacao_id)));
            if (!repor) return dizer('Não há nenhuma alteração minha para desfazer.', acoesDoExtrato());
            return dizer(desfazer || !r.o_que ? 'Desfaço a última alteração?' : `${r.o_que}?`, [['Desfazer', repor, true],
                ['Cancelar', () => dizer('Ficou tudo como estava.', acoesDoExtrato())]]);
        }
        if (r.proposta) return proporDoAgente(r, antes, copia);
        mostrarDoInicio(escrever('sid', formatar(r.resposta), acoesDoExtrato()));
        falaDoAgente = true;
    }

    function proporDoAgente(r, antes, copia) {
        const p = r.proposta;
        const exemplo = (e, comuns) => {
            // O que muda igual em todas já está dito em cima.
            const muda = e.mudancas.filter(m => !comuns.has(m.campo) || m.antes);
            return `<tr><td>${escHtml(e.nome)}<small>${escHtml(e.detalhe)}</small>${muda.map(m =>
                `<div class="sid-muda"><span>${escHtml(m.campo)}</span> ${m.antes ? `<s>${escHtml(m.antes)}</s> → ` : ''}<b>${escHtml(m.depois || 'vazio')}</b></div>`).join('')}</td></tr>`;
        };
        const passos = p.passos.map(x => {
            const comuns = new Set(x.mudancas.filter(m => m.includes(': “')).map(m => m.split(':')[0]));
            return `<div class="sid-passo"><p><b>${escHtml(x.titulo)}</b></p>
                ${x.mudancas.length ? `<ul>${x.mudancas.map(m => `<li>${escHtml(m)}</li>`).join('')}</ul>` : ''}
                <table class="sid-lista">${x.exemplos.map(e => exemplo(e, comuns)).join('')}</table>
                ${x.total > x.exemplos.length ? `<p>E mais ${x.total - x.exemplos.length}.</p>` : ''}</div>`;
        }).join('');
        const msg = escrever('sid', `${formatar(r.resposta)}${passos}
            ${p.avisos.length ? `<div class="sid-avisos"><p>Atenção</p><ul>${p.avisos.map(a => `<li>${escHtml(a)}</li>`).join('')}</ul></div>` : ''}
            <p>Confirma?</p>`, [
            [p.botao, () => confirmar(p.id, antes, copia), true],
            ['Cancelar', () => {
                pedir('/api/sid/cancelar', { conversa: conversaId, proposta: p.id }).catch(() => {});
                dizer('Ficou tudo como estava.', acoesDoExtrato());
            }]]);
        mostrarDoInicio(msg);
    }

    function confirmar(id, antes, copia) {
        return trabalhar('A gravar...', async pronto => {
            const r = await pedir('/api/sid/confirmar', { conversa: conversaId, proposta: id, confirmado: true });
            pronto();
            if (r.error) return falha(r.error, acoesDoExtrato());
            if (r.extrato) {
                const mudar = new Map(r.extrato.mudar.map(t => [t.id, t])), fora = new Set(r.extrato.retirar);
                receber(antes, porGravar().filter(t => !fora.has(t.id)).map(t => ({ ...t, ...mudar.get(t.id) })));
                desfazer = async () => {
                    parsedTransactions = copia;
                    desfazer = null;
                    atualizarTabela();
                    dizer(`Desfeito. ${faltaFazer()}`, acoesDoExtrato());
                };
                return dizer(`${r.resposta} ${faltaFazer()}`, acoesDoExtrato());
            }
            if (!r.operacao_id) return dizer(r.resposta, acoesDoExtrato());
            desfazer = () => desfazerOperacao(r.operacao_id);
            const extra = acoesDoExtrato().filter(a => a && a[0] !== 'Desfazer');
            dizer(r.resposta, [['Desfazer', () => desfazer()], ...extra]);
            atualizarTelas(r.areas);
        });
    }

    function desfazerOperacao(id) {
        return trabalhar('A desfazer...', async pronto => {
            const r = await pedir(`/api/sid/desfazer_operacao/${id}`, { confirmado: true, conversa: conversaId });
            desfazer = null;
            pronto();
            if (r.error) return falha(r.error, acoesDoExtrato());
            dizer(r.resposta, acoesDoExtrato());
            atualizarTelas(r.areas);
        });
    }

    // "Hoje" é o dia de quem escreve, não o do servidor.
    function relogio() {
        const d = new Date(), dois = n => String(n).padStart(2, '0');
        return { hoje: `${d.getFullYear()}-${dois(d.getMonth() + 1)}-${dois(d.getDate())}`, fuso: -d.getTimezoneOffset() };
    }

    function responder(r) {
        const { linhas, grupos, mais } = r.consulta;
        const corpo = linhas ? tabela(linhas) : `<table class="sid-lista">${grupos.map(g => `<tr>
            <td>${escHtml(g.nome)}<small>${escHtml(g.detalhe ?? lancamentos(g.quantidade))}</small></td>
            <td>${escHtml(g.moeda || '')} ${formatCurrency(g.valor)}</td></tr>`).join('')}</table>`;
        escrever('sid', `<p>${escHtml(r.resposta)}</p>${corpo}${mais ? `<p>E mais ${mais}.</p>` : ''}`, acoesDoExtrato());
        mostrarDoInicio([...conversa.querySelectorAll('.sid-msg.sid')].pop());
    }

    function proporLancamento(r) {
        const lancar = categoria => () => trabalhar('A lançar...', async pronto => {
            const f = await pedir('/api/sid/lancar', { lancamento: { ...r.novo, categoria }, confirmado: true, ...relogio() });
            pronto();
            if (f.error) return falha(f.error);
            // "Desfazer" repõe correções. Aqui não pode desfazer uma anterior por engano.
            if (f.gravados) desfazer = null;
            dizer(f.resposta, [f.gravados && ['Ver Despesas Mensais', () => verDespesas(f.periodo)], ...acoesDoExtrato()]);
            atualizarDespesas();
        });
        dizer(r.sugestao ? `${r.resposta} Pelo histórico, sugiro a categoria ${r.sugestao}.` : r.resposta, [
            r.sugestao && [`Lançar em ${r.sugestao}`, lancar(r.sugestao), true],
            [r.sugestao ? 'Lançar sem categoria' : 'Lançar', lancar(r.novo.categoria), !r.sugestao],
            ['Cancelar', () => dizer('Não lancei nada.', acoesDoExtrato())],
        ]);
    }

    function propor(r) {
        const { total, extrato, operacao } = r.confirmar;
        const verbo = { confirmar_sugestoes: 'Confirmar', excluir: 'Retirar' }[operacao.acao];
        escrever('sid', `<p>${escHtml(r.resposta)}</p>${tabela(r.exemplos)}
            ${total > r.exemplos.length ? `<p>E mais ${total - r.exemplos.length}.</p>` : ''}`, [
            extrato ? [verbo === 'Confirmar' ? `Confirmar ${plural(total, 'sugestão', 'sugestões')}` : `${verbo || 'Alterar'} ${lancamentos(total)}`,
                () => executar({ operacao, confirmado: true }), true]
            : [`Alterar ${lancamentos(total)}`, () => trabalhar('A alterar...', async pronto => {
                const f = await pedir('/api/sid/aplicar', { ...r.confirmar, confirmado: true });
                pronto();
                if (f.error) return falha(f.error);
                if (f.alteracao_id) desfazer = () => desfazerGravados(f.alteracao_id);
                dizer(f.resposta, [desfazer && ['Desfazer', () => desfazer()]]);
                atualizarDespesas();
            }), true],
            ['Cancelar', () => dizer('Ficou tudo como estava.', acoesDoExtrato())],
        ]);
    }

    function desfazerGravados(id) {
        return trabalhar('A desfazer...', async pronto => {
            const r = await pedir(`/api/sid/desfazer/${id}`, { confirmado: true });
            desfazer = null;
            pronto();
            if (r.error) return falha(r.error);
            dizer(r.resposta);
            atualizarDespesas();
        });
    }

    function proporGravar() {
        guardarEdicoesDaRevisao();
        const linhas = porGravar();
        // Sem extrato ou sem moeda não há o que confirmar: segue a explicação.
        if (!linhas.length || linhas.some(t => !t.moeda)) {
            return dizer(linhas.length ? faltaFazer() : 'Não há nenhum extrato por gravar. Anexe um para começar.', acoesDoExtrato());
        }
        const n = linhas.filter(semCategoria).length;
        dizer(`Gravo ${lancamentos(linhas.length)} em Despesas Mensais?${n ? ` ${n === 1 ? '1 fica' : `${n} ficam`} sem categoria.` : ''}`, [
            [`Gravar ${lancamentos(linhas.length)}`, gravar, true],
            ['Cancelar', () => dizer('Não gravei nada.', acoesDoExtrato())]]);
    }

    function gravar() {
        guardarEdicoesDaRevisao();
        const linhas = porGravar();
        if (!linhas.length) return dizer('Não há nenhum extrato por gravar. Anexe um para começar.');
        return trabalhar('A gravar...', async pronto => {
            const r = await pedir('/api/sid/gravar', { lancamentos: linhas, confirmado: true, conversa: conversaId, ...relogio() });
            pronto();
            if (r.error) return falha(r.error, acoesDoExtrato());
            if (r.gravados === undefined) return dizer(r.resposta, acoesDoExtrato());
            registrarMedicao();
            desfazer = null;
            if (tableBody.children.length) resetToUpload(); else parsedTransactions = [];
            const mes = linhas[0].periodo;
            dizer(r.resposta, [['Ver Despesas Mensais', () => verDespesas(mes)], ['Anexar outro extrato', () => ficheiro.click()]]);
            atualizarDespesas();
        });
    }

    // ── Outras telas ─────────────────────────────────────────────────────────
    // As telas são position: fixed, por isso offsetParent é sempre null.
    const visivel = id => $(id).getClientRects().length > 0;

    const TELAS = {
        despesas: ['despesasMensaisModule', () => loadDespesasMensais()],
        receitas: ['receitasMensaisModule', () => loadReceitasMensais()],
        planejamento: ['budgetModule', () => loadBudget()],
        investimentos: ['lctoInvestimentosModule', () => loadLctoInvestimentos()],
        reservas: ['reservasModule', () => loadReservas()],
        trader: ['traderModule', () => loadTraderPositions()],
        impostos: ['impostosModule', () => loadImpostosTable()],
        emprestimos: ['emprestimosModule', () => loadEmprestimos()],
        categorias_despesa: ['cadDespesasModule', () => loadDespesas()],
        categorias_receita: ['cadReceitasModule', () => loadReceitas()],
        contas: ['cadContasModule', () => loadContas()],
        tipos_investimento: ['cadInvestimentosModule', () => loadInvestimentos()],
        tipos_imposto: ['cadTipoImpostoModule', () => loadTipoImposto()],
    };

    // Se a tela da área alterada estiver aberta, mostra logo os dados novos.
    function atualizarTelas(areas) {
        for (const area of new Set(areas.map(a => a.replace('_mensal', '')))) {
            const [modulo, carregar] = TELAS[area] || [];
            if (modulo && $(modulo) && visivel(modulo)) carregar();
        }
    }
    const atualizarDespesas = () => atualizarTelas(['despesas']);

    async function verDespesas(mes) {
        openModule('despesas_mensais');
        $('dmMesRef').value = mes;
        await loadDespesasMensais();
        if (innerWidth <= 600) fechar();
    }

    async function abrirTabela() {
        openModule('extratos');
        if ([...$('uploadContaBancaria').options].some(o => o.value === conta)) $('uploadContaBancaria').value = conta;
        uploadSection.style.display = 'none';
        await showReviewScreen();
        if (innerWidth <= 600) fechar();
    }

    // ── Recomeçar ────────────────────────────────────────────────────────────
    function limparConversa() {
        if (ocupada) return;
        const n = porGravar().length;
        if (!n) return recomecar();
        dizer(`Tem ${lancamentos(n)} do extrato por gravar. Limpo a conversa e descarto ${n === 1 ? 'esse lançamento' : 'esses lançamentos'}?`, [
            ['Limpar e descartar', recomecar, true],
            ['Cancelar', () => dizer('Ficou tudo como estava.', acoesDoExtrato())]]);
    }

    // O que já foi gravado no MyFinance não é tocado.
    function recomecar() {
        if (porGravar().length) {
            if (tableBody.children.length) resetToUpload();
            parsedTransactions = [];
            reviewMedicaoId = null;
        }
        if (conversaId) pedir('/api/sid/limpar', { conversa: conversaId }).catch(() => {});
        conversaId = null;
        falaDoAgente = false;
        arquivos = [];
        pedidoPendente = conta = campo.value = campo.style.height = '';
        desfazer = ultimoEnvio = null;
        perguntou = false;
        conversa.replaceChildren();
        abrir();
    }

    // ── Abrir, fechar e escrever ─────────────────────────────────────────────
    function abrir() {
        painel.classList.add('aberto');
        botao.setAttribute('aria-expanded', 'true');
        if (!conversa.children.length) {
            const linhas = porGravar().length;
            escrever('sid', `<p>Olá, sou a SID.</p><p>Anexe um extrato em qualquer formato, até foto: eu leio, converto para o formato do MyFinance e categorizo com base no seu histórico.</p>
                <p>Também consulto, lanço e altero dados em todo o MyFinance, e ajusto pelo que vier numa planilha. Escreva como falaria com uma pessoa. Antes de alterar, mostro o que vai mudar e espero a sua confirmação.</p>
                ${linhas ? `<p>Tem ${lancamentos(linhas)} em revisão por gravar.</p>` : ''}`,
                [['Anexar extrato', () => ficheiro.click(), true], ...acoesDoExtrato()]);
        }
        campo.focus();
    }

    function fechar() {
        painel.classList.remove('aberto');
        botao.setAttribute('aria-expanded', 'false');
        botao.focus();
    }

    function submeter() {
        const texto = campo.value.trim();
        if (!texto || ocupada) return;
        campo.value = '';
        campo.style.height = '';
        if (respondeu(texto)) return;
        if (arquivos.length) {
            // A resposta à pergunta da conta também pode ser escrita.
            const c = (window.CONTAS_CACHE || []).find(x => (x.descricao || '').toLowerCase() === texto.toLowerCase());
            if (c) { escrever('eu', escHtml(texto)); return importar(c.descricao); }
            pedidoPendente = texto;
            escrever('eu', escHtml(texto));
            if (/planilha|ajust|compar|confer|cruz|atualiz/.test(semAcentos(texto))) return anexarPlanilha();
            const nomes = [...new Set((window.CONTAS_CACHE || []).map(x => x.descricao).filter(Boolean))];
            return dizer('Faço isso assim que ler o extrato. De que conta é?', opcoesDeConta(nomes));
        }
        mandar(texto);
    }

    botao.onclick = abrir;
    $('sidFechar').onclick = fechar;
    $('sidLimpar').onclick = limparConversa;
    anexar.onclick = () => ficheiro.click();
    enviar.onclick = submeter;
    ficheiro.onchange = () => {
        const lista = [...ficheiro.files];
        ficheiro.value = '';
        if (lista.length && !ocupada) anexarArquivos(lista);
    };
    campo.addEventListener('keydown', e => {
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); submeter(); }
    });
    campo.addEventListener('input', () => {
        campo.style.height = '';
        campo.style.height = `${campo.scrollHeight + 2}px`;
    });
    painel.addEventListener('keydown', e => { if (e.key === 'Escape') fechar(); });
    painel.addEventListener('dragover', e => { e.preventDefault(); painel.classList.add('soltar'); });
    painel.addEventListener('dragleave', e => { if (!painel.contains(e.relatedTarget)) painel.classList.remove('soltar'); });
    painel.addEventListener('drop', e => {
        e.preventDefault();
        painel.classList.remove('soltar');
        if (!ocupada && e.dataTransfer.files.length) anexarArquivos(e.dataTransfer.files);
    });
})();
