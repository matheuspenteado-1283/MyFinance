// Navegador para os testes: sem rede externa e com o TomSelect servido da pasta TOMSELECT.
const { chromium } = require('playwright');
const fs = require('node:fs');
const path = require('node:path');

const BASE = process.env.BASE_URL || 'http://127.0.0.1:5066';
const { TOMSELECT, CAPTURAS } = process.env;

async function preparar() {
    const browser = await chromium.launch();
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
    const page = await ctx.newPage();
    const erros = [];
    page.on('pageerror', e => erros.push(e.message));
    page.on('dialog', d => d.accept());
    await page.route(/^https?:\/\/(?!127\.0\.0\.1)/, r => {
        const u = r.request().url();
        if (u.includes('tom-select') && u.endsWith('.js')) return r.fulfill({ contentType: 'text/javascript', body: fs.readFileSync(path.join(TOMSELECT, 'js/tom-select.complete.min.js')) });
        if (u.includes('tom-select') && u.endsWith('.css')) return r.fulfill({ contentType: 'text/css', body: fs.readFileSync(path.join(TOMSELECT, 'css/tom-select.default.min.css')) });
        return r.abort();
    });
    const foto = async n => {
        if (!CAPTURAS) return;
        await page.waitForTimeout(700);  // fim das animações
        await page.screenshot({ path: path.join(CAPTURAS, n + '.png') });
    };
    return { browser, page, erros, foto, BASE };
}

module.exports = { preparar };
