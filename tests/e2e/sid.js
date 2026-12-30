// Teste do chat da SID no navegador. Precisa de tests/e2e/servidor.py acabado de arrancar.
const assert = require('node:assert');
const { preparar } = require('./comum');

const EXTRATO = 'Data,Descrição,Valor\n03/11/2026,DROGASIL,-62.90\n04/11/2026,COMPRA CONTINENTE PALMELA 9987,-10.00\n' +
    '05/11/2026,UBER TRIP 1,-7.00\n06/11/2026,UBER <img src=x onerror=window.xss=1> 2,-8.00\n07/11/2026,LOJA NOVA,-5.00\n';

(async () => {
    const { browser, page, erros, foto, BASE } = await preparar();
    const ultima = () => page.locator('.sid-msg.sid').last().textContent();
    const acao = nome => page.locator('.sid-acoes').getByRole('button', { name: nome, exact: true });
    const pronta = () => page.waitForFunction(() => !document.querySelector('.sid-pensando') && !document.getElementById('sidEnviar').disabled);
    const escrever = async t => { await page.fill('#sidTexto', t); await page.press('#sidTexto', 'Enter'); await pronta(); };
    const clicar = async n => { await acao(n).click(); await pronta(); };
    const entrar = async () => {
        await page.goto(BASE + '/_entrar');
        await page.goto(BASE + '/');
        await page.waitForFunction(() => document.getElementById('userNameLabel').innerText.includes('a@t.pt'));
    };

    // Sem sessão, o símbolo não aparece
    await page.goto(BASE + '/');
    await page.waitForSelector('#loginContainer', { state: 'visible' });
    assert.ok(!await page.isVisible('#sidAbrir'));

    await entrar();
    await foto('sid-1-simbolo');
    await page.click('#sidAbrir');
    assert.match(await ultima(), /sou a SID/);

    // Anexar: pergunta a conta, lê e pergunta a moeda
    await page.setInputFiles('#sidArquivo', { name: 'novembro.csv', mimeType: 'text/csv', buffer: Buffer.from(EXTRATO) });
    await acao('Banco Novo').waitFor();
    await clicar('Banco Novo');
    const resumo = await ultima();
    assert.match(resumo, /Li 5 lançamentos/);
    assert.match(resumo, /O agente aprendeu este formato/);
    assert.match(resumo, /11\/2026/);
    assert.match(resumo, /1 com a categoria do seu histórico/);
    assert.match(resumo, /Sugestão: Mercado/);
    assert.match(resumo, /Não encontrei a moeda de 5 lançamentos/);
    assert.equal(await page.evaluate(() => window.xss), undefined);
    assert.equal(await acao('Gravar 5 lançamentos').count(), 0);
    await foto('sid-2-resumo');
    await clicar('BRL');
    await clicar('Sim, lembrar');

    // Correções em massa e desfazer
    // A SID pergunta sempre antes de mudar, mesmo no que ainda não foi gravado.
    await escrever('tudo que for Uber é Transporte');
    assert.match(await ultima(), /Mudo 2 lançamentos com “uber” para: categoria Transporte\?/);
    await foto('sid-3-pergunta');
    assert.equal(await page.evaluate(() => parsedTransactions.filter(t => t.categoria === 'Transporte').length), 0);
    await escrever('não');
    assert.equal(await page.evaluate(() => parsedTransactions.filter(t => t.categoria === 'Transporte').length), 0);
    await escrever('sim');
    assert.match(await ultima(), /Não tenho nada à espera/);
    await escrever('tudo que for Uber é Transporte');
    await escrever('sim, pode');
    assert.match(await ultima(), /Mudei 2 lançamentos com “uber”: categoria Transporte/);
    await clicar('Desfazer');
    assert.equal(await page.evaluate(() => parsedTransactions.filter(t => t.categoria === 'Transporte').length), 0);
    await escrever('tudo que for Uber é Transporte');
    await clicar('Alterar 2 lançamentos');
    await clicar('Confirmar 1 sugestão');
    await foto('sid-3-correcoes');

    // A tabela e o chat mostram o mesmo extrato
    await clicar('Ver tabela');
    await page.waitForSelector('#tableBody tr', { state: 'visible' });
    assert.equal(await page.evaluate(() => document.querySelector('#tableBody tr:nth-child(3) .col-categoria select').value), 'Transporte');
    await page.fill('#tableBody tr:nth-child(5) input[id^=com_]', 'nota minha');
    await escrever('Loja nova é lazer');
    await clicar('Alterar 1 lançamento');
    assert.equal(await page.evaluate(() => document.querySelector('#tableBody tr:nth-child(5) .col-categoria select').value), 'Lazer');
    assert.equal(await page.inputValue('#tableBody tr:nth-child(5) input[id^=com_]'), 'nota minha');
    await escrever('muda os Comentários da Drogasil para SID-301226');
    assert.equal(await page.inputValue('#tableBody tr:nth-child(1) input[id^=com_]'), '');
    await escrever('confirmo');
    assert.match(await ultima(), /comentário “SID-301226”/);
    assert.equal(await page.inputValue('#tableBody tr:nth-child(1) input[id^=com_]'), 'SID-301226');
    await foto('sid-4-tabela');
    await escrever('isto não faz sentido nenhum');
    assert.match(await ultima(), /por exemplo/);

    // Gravar escrevendo
    let gravou = false;
    page.on('request', x => { gravou = gravou || x.url().endsWith('/api/sid/gravar'); });
    await escrever('grava');
    assert.match(await ultima(), /Gravo 5 lançamentos em Despesas Mensais\?/);
    assert.ok(!gravou, 'gravou sem confirmação');
    const [r] = await Promise.all([page.waitForResponse(x => x.url().endsWith('/api/sid/gravar')), escrever('pode gravar')]);
    assert.equal((await r.json()).gravados, 5);
    assert.deepEqual(r.request().postDataJSON().lancamentos.map(t => [t.categoria, t.moeda, t.periodo, t.conta_bancaria]),
        ['Saúde', 'Mercado', 'Transporte', 'Transporte', 'Lazer'].map(c => [c, 'BRL', '2026-11', 'Banco Novo']));
    assert.match(await ultima(), /Gravei 5 lançamentos/);

    // Correção nos já gravados: confirma, altera e desfaz
    await clicar('Ver Despesas Mensais');
    await page.waitForFunction(() => document.getElementById('dmTableBody').textContent.includes('LOJA NOVA'));
    assert.match(await page.textContent('#dmTableBody'), /nota minha/);
    // Tudo o que a SID grava leva a marca do dia, sem apagar o comentário do usuário.
    const marca = await page.evaluate(() => { const d = new Date(), z = n => String(n).padStart(2, '0'); return `SID-${z(d.getDate())}${z(d.getMonth() + 1)}${z(d.getFullYear() % 100)}`; });
    assert.equal(await page.evaluate(m => [...document.querySelectorAll('#dmTableBody tr')].filter(t => t.textContent.includes(m)).length, marca), 5);
    assert.match(await page.textContent('#dmTableBody'), new RegExp(`nota minha ${marca}`));
    await escrever('muda Uber para Lazer');
    assert.match(await ultima(), /Encontrei 2 lançamentos gravados/);
    await foto('sid-5-gravados');
    await clicar('Alterar 2 lançamentos');
    assert.match(await ultima(), /alterei 2 lançamentos/);
    // A tabela atrás do chat mostra logo a mudança, sem recarregar a página.
    const categorias = c => page.waitForFunction(c => [...document.querySelectorAll('#dmTableBody tr')].filter(t => /UBER/.test(t.textContent)).every(t => t.textContent.includes(c)), c, { timeout: 5000 });
    await categorias('Lazer');
    await escrever('desfaz');
    assert.match(await ultima(), /Desfaço a última correção\?/);
    await escrever('ok');
    assert.match(await ultima(), /repus 2 lançamentos/);
    await categorias('Transporte');

    await escrever('muda os Comentários e coloca LOTE-77');
    assert.match(await ultima(), /Mudo para: comentário “LOTE-77”/);
    assert.ok(!/LOTE-77.*LOTE-77/s.test(await page.textContent('#dmTableBody')));
    await foto('sid-6-comentarios');
    await escrever('sim, menos os da Drogasil');
    assert.ok(!/LOTE-77.*LOTE-77/s.test(await page.textContent('#dmTableBody')));
    await escrever('muda os Comentários e coloca LOTE-77');
    await clicar('Alterar 8 lançamentos');
    await page.waitForFunction(() => (document.getElementById('dmTableBody').textContent.match(/LOTE-77/g) || []).length >= 5);
    await escrever('desfaz');
    await clicar('Desfazer');
    await page.waitForFunction(() => /nota minha/.test(document.getElementById('dmTableBody').textContent));

    // Perguntas: responde com os dados, sem alterar nada
    await escrever('Quais lançamentos foram feitos hoje?');
    assert.match(await ultima(), /Não há lançamentos com data de .* Encontrei \d+ lançamentos com gravação em/);
    await foto('sid-7-hoje');
    await escrever('quanto gastei em 11/2026 por categoria?');
    assert.match(await ultima(), /Transporte/);
    await foto('sid-8-categorias');

    // Lançamento novo: propõe, espera a confirmação e aparece na tabela
    // O resto do app
    await escrever('Quanto tenho investido?');
    assert.match(await ultima(), /BRL 1\.000,00 e EUR 500,00 \(ao todo, EUR 660,00/);
    assert.match(await ultima(), /ETF · Corretora/);
    await foto('sid-10-investimentos');
    await escrever('como está o meu orçamento em 11/2026?');
    assert.match(await ultima(), /planejado EUR 405,00/);
    await foto('sid-11-planejamento');

    await escrever('gastei 12,50 reais no Almoço Teste em 09/11/2026');
    assert.match(await ultima(), /Almoço Teste: BRL 12,50, data 09\/11\/2026/);
    await foto('sid-9-lancar');
    await page.locator('.sid-acoes button', { hasText: /^Lançar/ }).last().click();
    await pronta();
    assert.match(await ultima(), /Lançado em Despesas Mensais: Almoço Teste, .*período 11\/2026, marcado com SID-\d{6}/);
    await page.waitForFunction(() => document.getElementById('dmTableBody').textContent.includes('Almoço Teste'));

    // Segundo envio do mesmo extrato: aprendeu, lembra a moeda e não duplica
    await page.setInputFiles('#sidArquivo', { name: 'novembro.csv', mimeType: 'text/csv',
        buffer: Buffer.from(EXTRATO + '08/11/2026,UBER EATS 55,-9.00\n') });
    await acao('Banco Novo').waitFor();
    await clicar('Banco Novo');
    assert.match(await ultima(), /5 já gravados antes/);
    assert.deepEqual(await page.evaluate(() => { const t = parsedTransactions.at(-1); return [t.categoria, t.moeda]; }), ['Transporte', 'BRL']);
    assert.ok(await acao('Gravar 1 lançamento').isVisible());

    // Foto: vai para o agente, com aviso. Arquivo que não abre: diz porquê.
    const png = await page.evaluate(() => { const c = document.createElement('canvas'); c.width = c.height = 300; return c.toDataURL('image/png').split(',')[1]; });
    await page.setInputFiles('#sidArquivo', [{ name: 'foto.png', mimeType: 'image/png', buffer: Buffer.from(png, 'base64') },
        { name: 'vazio.csv', mimeType: 'text/csv', buffer: Buffer.from('') }]);
    await clicar('Banco Novo');
    assert.match(await ultima(), /Li 1 lançamento, em EUR.*O agente leu a imagem/s);
    assert.match(await ultima(), /compare com o extrato antes de gravar/);
    assert.match(await ultima(), /vazio\.csv ficou por ler\. O arquivo está vazio/);
    await foto('sid-12-imagem');
    // Ler de novo substitui, não soma
    const antes = await page.evaluate(() => parsedTransactions.length);
    await clicar('Ler de novo');
    assert.equal(await page.evaluate(() => parsedTransactions.length), antes);

    // Limpar a conversa: pergunta se há extrato por gravar, e só então descarta
    await page.click('#sidLimpar');
    assert.match(await ultima(), /Limpo a conversa e descarto/);
    await foto('sid-13-limpar');
    await escrever('não');
    assert.equal(await page.evaluate(() => parsedTransactions.length), antes);
    await page.click('#sidLimpar');
    await clicar('Limpar e descartar');
    assert.equal(await page.locator('#sidConversa .sid-msg').count(), 1);
    assert.match(await ultima(), /sou a SID/);
    assert.equal(await page.evaluate(() => parsedTransactions.length), 0);
    await foto('sid-14-limpa');

    // Teclado e telemóvel
    await page.focus('#sidTexto');
    await page.keyboard.press('Escape');
    assert.ok(!await page.isVisible('#sidPainel'));
    assert.equal(await page.evaluate(() => document.activeElement.id), 'sidAbrir');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.click('#sidAbrir');
    await foto('sid-6-telemovel');
    const p = await page.locator('#sidPainel').boundingBox();
    assert.deepEqual([p.x, p.width, p.height], [0, 390, 844]);
    assert.ok(await page.evaluate(() => { const c = document.getElementById('sidConversa'); return c.scrollWidth <= c.clientWidth; }));

    assert.deepEqual(erros, []);
    await browser.close();
    console.log('ok sid');
})().catch(e => { console.error(e); process.exit(1); });
