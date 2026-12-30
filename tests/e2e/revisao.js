// Teste da tela de revisão no navegador. Precisa de tests/e2e/servidor.py a correr.
//   TOMSELECT=<pasta dist do tom-select> CAPTURAS=<pasta> node tests/e2e/revisao.js
const { chromium } = require('playwright');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const BASE = process.env.BASE_URL || 'http://127.0.0.1:5066';
const DIST = process.env.TOMSELECT;
const CAPTURAS = process.env.CAPTURAS;

const COM_MOEDA = 'Data,Descrição,Valor (R$)\n03/12/2026,DROGASIL,"-62,90"\n' +
    '04/12/2026,COMPRA CONTINENTE PALMELA 9987,"-10,00"\n05/12/2026,LOJA <b>NOVA</b>,"-5,00"\n';
const SEM_MOEDA = 'Data,Descrição,Valor\n06/12/2026,DROGASIL,-20.00\n07/12/2026,PADARIA XPTO,-3.00\n';

(async () => {
    const browser = await chromium.launch();
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
    const page = await ctx.newPage();
    const erros = [];
    page.on('pageerror', e => erros.push(e.message));
    page.on('dialog', d => d.accept());
    await page.route(/^https?:\/\/(?!127\.0\.0\.1)/, r => {
        const u = r.request().url();
        if (u.includes('tom-select') && u.endsWith('.js')) return r.fulfill({ contentType: 'text/javascript', body: fs.readFileSync(path.join(DIST, 'js/tom-select.complete.min.js')) });
        if (u.includes('tom-select') && u.endsWith('.css')) return r.fulfill({ contentType: 'text/css', body: fs.readFileSync(path.join(DIST, 'css/tom-select.default.min.css')) });
        return r.abort();
    });
    const foto = n => CAPTURAS ? page.screenshot({ path: path.join(CAPTURAS, n + '.png') }) : null;
    const abrir = async () => {
        await page.goto(BASE + '/_entrar');
        await page.goto(BASE + '/');
        await page.waitForFunction(() => document.getElementById('userNameLabel').innerText.includes('a@t.pt'));
        await page.evaluate(() => openModule('extratos'));
        await page.waitForSelector('#uploadBtn', { state: 'visible' });
        await page.waitForSelector('#uploadContaBancaria option[value="Banco Novo"]', { state: 'attached' });
    };
    const enviar = async (csv, conta = '') => {
        await page.selectOption('#uploadContaBancaria', conta);
        await page.setInputFiles('#fileInput', { name: 'extrato.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) });
        await page.click('#uploadBtn');
        await page.waitForSelector('#tableBody tr', { state: 'visible' });
    };
    const linha = t => page.locator('#tableBody tr', { hasText: t });

    // 1. Extrato em BRL: histórico, sugestão e sem categoria
    await abrir();
    await enviar(COM_MOEDA);
    assert.match(await page.textContent('#catPanel strong'), /1 de 3 lançamentos categorizados/);
    assert.match(await linha('DROGASIL').locator('.col-origem').textContent(), /Seu histórico/);
    assert.match(await linha('CONTINENTE').locator('.col-origem').textContent(), /Sugestão: Mercado/);
    assert.match(await linha('LOJA').locator('.col-origem').textContent(), /Escolha a categoria/);
    assert.equal(await page.locator('#tableBody b', { hasText: 'NOVA' }).count(), 0, 'descrição interpretada como HTML');
    assert.equal(await linha('DROGASIL').locator('.moeda-select').inputValue(), 'BRL');
    assert.equal((await page.textContent('#sumOrig')).trim(), 'BRL 77,90');
    // A descrição tem de estar à vista ao lado da categoria a confirmar.
    const caixa = await linha('CONTINENTE').locator('.cat-sug').boundingBox();
    const texto = await linha('CONTINENTE').locator('.col-historico').boundingBox();
    assert.ok(texto.x < caixa.x && caixa.x + caixa.width <= 1440, 'descrição e sugestão não cabem no ecrã');
    await foto('1-revisao');

    // 2. Filtro e confirmação da sugestão
    await page.click('text=Precisam de você (2)');
    assert.equal(await page.locator('#tableBody tr:visible').count(), 2);
    await linha('CONTINENTE').getByRole('button', { name: 'Confirmar' }).click();
    assert.match(await page.textContent('#catPanel strong'), /2 de 3/);
    assert.equal(await page.evaluate(() => parsedTransactions[1].categoria), 'Mercado');
    await page.click('text=Todos (3)');

    // 3. Trocar uma linha de despesa para receita não mantém a categoria de despesa
    await linha('LOJA').locator('input[type=checkbox]').check();
    assert.equal(await page.evaluate(() => parsedTransactions[2].categoria), 'Não Categorizado');
    await linha('LOJA').locator('input[type=checkbox]').uncheck();

    // 4. Salvar
    const [gravacao] = await Promise.all([
        page.waitForResponse(r => r.url().endsWith('/api/despesas_mensais/batch')), page.click('#saveMensaisBtn')]);
    assert.equal(gravacao.status(), 200);
    const enviado = gravacao.request().postDataJSON();
    assert.deepEqual(enviado.map(r => [r.moeda, r.valor_original, r.valor_eur, r.categoria_final]),
        [['BRL', 62.9, 10.06, 'Saúde'], ['BRL', 10, 1.6, 'Mercado'], ['BRL', 5, 0.8, 'Não Categorizado']]);

    // 5. Extrato sem moeda: bloqueia, pergunta e lembra na conta
    await abrir();
    await enviar(SEM_MOEDA, 'Banco Novo');
    assert.ok(await page.isDisabled('#saveMensaisBtn'));
    assert.match(await page.textContent('.cat-moeda'), /2 lançamentos sem moeda identificada/);
    await foto('2-moeda');
    await page.fill('#tableBody tr:nth-child(2) input[id^=com_]', 'nota minha');
    await page.locator('.cat-moeda button', { hasText: 'EUR' }).click();
    await page.waitForFunction(() => parsedTransactions.every(t => t.moeda === 'EUR' && t.valor_eur));
    await page.waitForFunction(() => !document.getElementById('saveMensaisBtn').disabled);
    assert.equal(await page.inputValue('#tableBody tr:nth-child(2) input[id^=com_]'), 'nota minha');
    await abrir();
    await enviar(SEM_MOEDA, 'Banco Novo');
    assert.equal(await page.evaluate(() => parsedTransactions[0].moeda), 'EUR', 'a conta não lembrou a moeda');

    // 6. Telemóvel: a página não ganha rolagem horizontal
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(800);
    await foto('3-telemovel');
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'rolagem horizontal');

    assert.ok((await page.locator('#reviewTableContainer').boundingBox()).height > 350, 'tabela esmagada');
    await page.locator('#saveMensaisBtn').scrollIntoViewIfNeeded();
    const botao = await page.locator('#saveMensaisBtn').boundingBox();
    assert.ok(botao.y >= 0 && botao.y + botao.height <= 844, 'não se chega ao botão de salvar');

    // 7. Despesas Mensais: totais por moeda, aviso e recálculo
    await page.setViewportSize({ width: 1440, height: 900 });
    await abrir();
    await page.evaluate(() => openModule('despesas_mensais'));
    await page.evaluate(() => { document.getElementById('dmMesRef').value = '2026-11'; return loadDespesasMensais(); });
    await page.waitForFunction(() => document.getElementById('dmTableBody').textContent.includes('SEM COTACAO'));
    const subtotal = page.locator('#dmTableBody tr', { hasText: 'SUBTOTAL' });
    assert.match(await subtotal.textContent(), /BRL 200,00EUR 100,00/);
    assert.match(await subtotal.textContent(), /incompleto/);
    assert.match(await page.textContent('#dmTotalConvertido'), /incompleto/);
    await page.waitForSelector('#dmSemCotacao button');
    assert.match(await page.textContent('#dmSemCotacao'), /1 lançamento sem cotação/);
    await foto('4-despesas');
    await page.click('#dmSemCotacao button');
    await page.waitForFunction(() => document.getElementById('dmSemCotacao').hidden);
    await page.waitForFunction(() => !document.getElementById('dmTableBody').textContent.includes('incompleto'));
    await page.evaluate(() => { document.getElementById('dmMoedaConversao').value = 'BRL'; updateDmCards(); });
    assert.match(await page.textContent('#dmTotalConvertido'), /825,00/);  // 200 + 100 / 0,16

    assert.deepEqual(erros, []);
    await browser.close();
    console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
