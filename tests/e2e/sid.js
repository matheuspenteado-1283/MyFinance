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
    await escrever('tudo que for Uber é Transporte');
    assert.match(await ultima(), /Mudei 2 lançamentos com “uber”: categoria Transporte/);
    await clicar('Desfazer');
    assert.equal(await page.evaluate(() => parsedTransactions.filter(t => t.categoria === 'Transporte').length), 0);
    await escrever('tudo que for Uber é Transporte');
    await clicar('Confirmar 1 sugestão');
    await foto('sid-3-correcoes');

    // A tabela e o chat mostram o mesmo extrato
    await clicar('Ver tabela');
    await page.waitForSelector('#tableBody tr', { state: 'visible' });
    assert.equal(await page.evaluate(() => document.querySelector('#tableBody tr:nth-child(3) .col-categoria select').value), 'Transporte');
    await page.fill('#tableBody tr:nth-child(5) input[id^=com_]', 'nota minha');
    await escrever('Loja nova é lazer');
    assert.equal(await page.evaluate(() => document.querySelector('#tableBody tr:nth-child(5) .col-categoria select').value), 'Lazer');
    assert.equal(await page.inputValue('#tableBody tr:nth-child(5) input[id^=com_]'), 'nota minha');
    await foto('sid-4-tabela');
    await escrever('isto não faz sentido nenhum');
    assert.match(await ultima(), /por exemplo/);

    // Gravar escrevendo
    const [r] = await Promise.all([page.waitForResponse(x => x.url().endsWith('/api/sid/gravar')), escrever('grava')]);
    assert.equal((await r.json()).gravados, 5);
    assert.deepEqual(r.request().postDataJSON().lancamentos.map(t => [t.categoria, t.moeda, t.periodo, t.conta_bancaria]),
        ['Saúde', 'Mercado', 'Transporte', 'Transporte', 'Lazer'].map(c => [c, 'BRL', '2026-11', 'Banco Novo']));
    assert.match(await ultima(), /Gravei 5 lançamentos/);

    // Correção nos já gravados: confirma, altera e desfaz
    await clicar('Ver Despesas Mensais');
    await page.waitForFunction(() => document.getElementById('dmTableBody').textContent.includes('LOJA NOVA'));
    assert.match(await page.textContent('#dmTableBody'), /nota minha/);
    await escrever('muda Uber para Lazer');
    assert.match(await ultima(), /Encontrei 2 lançamentos gravados/);
    await foto('sid-5-gravados');
    await clicar('Alterar 2 lançamentos');
    assert.match(await ultima(), /alterei 2 lançamentos/);
    await escrever('desfaz');
    assert.match(await ultima(), /repus 2 lançamentos/);

    // Segundo envio do mesmo extrato: aprendeu, lembra a moeda e não duplica
    await page.setInputFiles('#sidArquivo', { name: 'novembro.csv', mimeType: 'text/csv',
        buffer: Buffer.from(EXTRATO + '08/11/2026,UBER EATS 55,-9.00\n') });
    await acao('Banco Novo').waitFor();
    await clicar('Banco Novo');
    assert.match(await ultima(), /5 já gravados antes/);
    assert.deepEqual(await page.evaluate(() => { const t = parsedTransactions.at(-1); return [t.categoria, t.moeda]; }), ['Transporte', 'BRL']);
    assert.ok(await acao('Gravar 1 lançamento').isVisible());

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
