// Conversa com o agente no navegador. Precisa de SID_AGENTE=1 tests/e2e/servidor.py acabado de arrancar.
const assert = require('node:assert');
const { preparar } = require('./comum');

(async () => {
    const { browser, page, erros, foto, BASE } = await preparar();
    const ultima = () => page.locator('.sid-msg.sid').last().innerText();
    const acao = nome => page.locator('.sid-acoes').getByRole('button', { name: nome, exact: true });
    const pronta = () => page.waitForFunction(() => !document.querySelector('.sid-pensando') && !document.getElementById('sidEnviar').disabled);
    const escrever = async t => { await page.fill('#sidTexto', t); await page.press('#sidTexto', 'Enter'); await pronta(); };
    const clicar = async n => { await acao(n).click(); await pronta(); };
    const marcadas = n => page.waitForFunction(n => [...document.querySelectorAll('#dmTableBody tr')].filter(t => t.textContent.includes('SID-301226')).length === n, n, { timeout: 5000 });

    await page.goto(BASE + '/_entrar');
    await page.goto(BASE + '/');
    await page.waitForFunction(() => document.getElementById('userNameLabel').innerText.includes('a@t.pt'));
    await page.evaluate(() => openModule('despesas_mensais'));
    await page.fill('#dmMesRef', '2026-11');
    await page.waitForFunction(() => document.getElementById('dmTableBody').textContent.includes('CONTINENTE'));
    await page.click('#sidAbrir');
    assert.match(await ultima(), /sou a SID/);

    // O pedido que falhou: mostra o antes e o depois, espera o sim e só então muda, com a tela atualizada
    await escrever('Altere os comentários das despesas lançados em 30.12.26 colocando SID-301226');
    assert.match(await ultima(), /preparei o comentário SID-301226.*Alterar 2 linhas em Despesas Mensais.*Comentários: “SID-301226”.*Confirma\?/s);
    await foto('ag-1-proposta');
    await marcadas(0);
    await escrever('sim, pode');
    assert.match(await ultima(), /Pronto: alterei 2 linhas em Despesas Mensais/);
    await marcadas(2);

    // Continua a conversa, cancela e volta a pedir
    await escrever('agora faz o mesmo no Continente');
    await escrever('não');
    assert.match(await ultima(), /Ficou tudo como estava/);
    await escrever('agora faz o mesmo no Continente');
    await clicar('Alterar 1');
    await marcadas(3);
    await clicar('Desfazer');
    assert.match(await ultima(), /repus 1 linha/);
    await marcadas(2);

    // Resposta em texto, com lista; um "sim" a uma pergunta do agente vai para o agente
    await escrever('quanto gastei em novembro?');
    assert.equal(await page.locator('.sid-msg.sid').last().locator('li').count(), 2);
    assert.match(await ultima(), /Quer ver <b>outro<\/b> mês\?/);
    await foto('ag-2-resposta');
    await escrever('sim');
    assert.match(await ultima(), /Claro\. Qual\?/);

    // Descrição, valor e data, mais uma inserção, na mesma proposta
    await escrever('corrige o talho e lança o almoço');
    assert.match(await ultima(), /Descrição CONTINENTE PALMELA 1123 → TALHO/);
    assert.match(await ultima(), /EUR 100,00 → EUR 80,00/);
    await foto('ag-3-varias');
    await clicar('Confirmar 2 mudanças');
    await page.waitForFunction(() => /TALHO/.test(document.getElementById('dmTableBody').textContent) && /Almoço/.test(document.getElementById('dmTableBody').textContent));
    await page.reload();
    await page.waitForFunction(() => document.getElementById('userNameLabel').innerText.includes('a@t.pt'));
    await page.click('#sidAbrir');
    await escrever('desfaz');
    assert.match(await ultima(), /Desfaço .*a alteração de 1 linha.*a inserção de 1 linha/);
    await clicar('Desfazer');
    assert.match(await ultima(), /repus 2 linhas/);

    // Planilha: escolher "Ajustar dados" ou pedir logo por escrito
    const csv = { name: 'plano.csv', mimeType: 'text/csv', buffer: Buffer.from('Categoria;Novembro\nMercado;450,00\nSaúde;5,00\nNada;3,00\n') };
    await page.setInputFiles('#sidArquivo', csv);
    await acao('Ajustar dados').waitFor();
    await foto('ag-4-anexo');
    await clicar('Ajustar dados');
    assert.match(await ultima(), /Recebi a planilha, com 4 linhas/);
    await escrever('compara com a planilha');
    assert.match(await ultima(), /Alterar 1 linha em Planejamento.*Nov.*EUR 400,00 → EUR 450,00/s);
    await foto('ag-5-planilha');
    await clicar('Cancelar');
    await page.setInputFiles('#sidArquivo', csv);
    await acao('Ajustar dados').waitFor();
    await escrever('compara com a planilha');
    await clicar('Alterar 1');
    assert.match(await ultima(), /alterei 1 linha em Planejamento/);

    // Extrato aberto: o agente propõe, o navegador muda e grava
    const png = await page.evaluate(() => { const c = document.createElement('canvas'); c.width = c.height = 300; return c.toDataURL('image/png').split(',')[1]; });
    await page.setInputFiles('#sidArquivo', { name: 'foto.png', mimeType: 'image/png', buffer: Buffer.from(png, 'base64') });
    await acao('Banco Novo').waitFor();
    await clicar('Banco Novo');
    await escrever('talho da foto é mercado');
    assert.equal(await page.evaluate(() => parsedTransactions[0].categoria), 'Não Categorizado');
    await clicar('Alterar 1');
    assert.equal(await page.evaluate(() => parsedTransactions[0].categoria), 'Mercado');
    await escrever('guarda o extrato');
    assert.match(await ultima(), /Gravo 1 lançamento em Despesas Mensais\?/);
    await clicar('Gravar 1 lançamento');
    assert.match(await ultima(), /Gravei 1 lançamento/);

    // Agente fora do ar: diz porquê, e um pedido simples ainda se resolve
    await escrever('faz a tua magia');
    assert.match(await ultima(), /O agente não respondeu: não consegui ligar a ele\. Nada foi alterado/);
    await escrever('quantas despesas tenho?');
    assert.match(await ultima(), /tratei eu deste pedido/);
    await foto('ag-6-sem-agente');

    await page.click('#sidLimpar');
    assert.equal(await page.locator('#sidConversa .sid-msg').count(), 1);
    await page.setViewportSize({ width: 390, height: 844 });
    await escrever('Altere os comentários das despesas');
    await foto('ag-7-telemovel');
    assert.ok(await page.evaluate(() => { const c = document.getElementById('sidConversa'); return c.scrollWidth <= c.clientWidth; }));

    assert.deepEqual(erros, []);
    await browser.close();
    console.log('ok sid_agente');
})().catch(e => { console.error(e); process.exit(1); });
