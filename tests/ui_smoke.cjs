/* Run: node tests/ui_smoke.cjs. Requires Playwright and a Chromium executable.
 * Uses a separate temporary database; never opens the user's local account.
 */
const { chromium } = require('playwright');
const { spawn, spawnSync } = require('node:child_process');
const { mkdtempSync, readFileSync, rmSync } = require('node:fs');
const { tmpdir } = require('node:os');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '..');
const directory = mkdtempSync(path.join(tmpdir(), 'daytrader-ui-'));
const port = Number(process.env.DAYTRADER_TEST_PORT || 3137);
const base = `http://127.0.0.1:${port}`;
const seed = spawnSync('python3', ['-c', `from daytrader.engine import PaperEngine\nfrom datetime import datetime, timezone\nimport sys\ne=PaperEngine(sys.argv[1])\ne.propose(dict(isin='DE0007164600',name='SAP SE',side='buy',quantity='1',bid='123',ask='123.1',quote_at='2026-12-04T10:00:00+00:00',venue='XETRA',currency='EUR',stop='120',target='130'),now=datetime(2026,12,4,10,tzinfo=timezone.utc))`, path.join(directory, 'paper.sqlite3')], { cwd: root, encoding: 'utf8' });
if (seed.status !== 0) throw new Error(seed.stderr);
const server = spawn('python3', ['-m', 'daytrader.server', '--port', String(port), '--data-dir', directory], { cwd: root, stdio: ['ignore', 'pipe', 'pipe'] });
let browser;
async function waitForServer() { for (let i = 0; i < 80; i++) { try { const r = await fetch(`${base}/api/dashboard`); if (r.ok) return; } catch {} await new Promise((resolve) => setTimeout(resolve, 100)); } throw new Error('Testserver startet nicht.'); }
(async () => {
  await waitForServer();
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || '/usr/bin/chromium', headless: true, args: ['--no-sandbox'] });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1100 }, locale: 'de-DE', reducedMotion: 'reduce' });
  const runtimeErrors = []; const consoleErrors = [];
  page.on('pageerror', (e) => runtimeErrors.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error' && !m.text().includes('Failed to load resource: the server responded with a status of 400')) consoleErrors.push(m.text()); });
  await page.goto(base);
  await page.locator('#page-depot').waitFor({ state: 'visible' });
  await page.locator('#loading').waitFor({ state: 'hidden' });
  assert.match(await page.locator('#depot-metrics').innerText(), /10\.000,00/);
  assert.equal(await page.locator('.fill-proposal').count(), 1);
  await page.locator('.fill-proposal').click();
  await page.locator('#fill-dialog').waitFor({ state: 'visible' });
  assert.equal(await page.evaluate(() => document.activeElement.id), 'fill-cancel');
  await page.locator('#fill-confirm').click();
  await page.locator('#proposal-feedback').waitFor({ state: 'visible' });
  assert.match(await page.locator('#proposal-feedback').innerText(), /geschlossen|alt|Kur|veraltet|Wochenende/i);
  const equity = await page.locator('#depot-metrics .metric-value').first().innerText();
  await page.locator('[data-page="simulation"]').click();
  await page.locator('#simulation-form button[type="submit"]').click();
  await page.locator('.quantile-chart').waitFor();
  assert.match(await page.locator('#simulation-result').innerText(), /SYNTHETISCHE DEMO/);
  assert.ok(await page.locator('.probability-track span').evaluate((el) => parseFloat(el.style.width)) >= 0);
  await page.locator('[data-page="analysen"]').click();
  assert.equal(await page.locator('.skill').count(), 11);
  await page.locator('#analysis-form button[type="submit"]').click();
  await page.locator('#analysis-result .notice').waitFor();
  assert.match(await page.locator('#analysis-result').innerText(), /2026-10-19.*USD/s);
  await page.locator('[data-page="import"]').click();
  await page.locator('#import-content').fill(readFileSync(path.join(root, 'examples/tr-transactions.csv'), 'utf8'));
  await page.locator('#import-form button[type="submit"]').click();
  await page.locator('#commit-import').waitFor();
  assert.equal(await page.locator('#commit-import').isEnabled(), true);
  assert.match(await page.locator('#import-preview').innerText(), /10\.000,00/);
  await page.locator('#commit-import').click();
  await page.locator('#import-feedback.success').waitFor();
  assert.match(await page.locator('#import-feedback').innerText(), /3 Transaktionen/);
  await page.locator('#import-form button[type="submit"]').click();
  await page.locator('#commit-import').waitFor();
  assert.equal(await page.locator('#commit-import').isEnabled(), false);
  assert.match(await page.locator('#import-preview').innerText(), /3 DUPLIKATE/);
  await page.locator('[data-page="depot"]').click();
  await page.locator('#source-depot').click();
  assert.match(await page.locator('#positions').innerText(), /SAP SE/);
  assert.match(await page.locator('#depot-metrics').innerText(), /9\.783,00/);
  await page.locator('#source-paper').click();
  assert.equal(await page.locator('#depot-metrics .metric-value').first().innerText(), equity);
  await page.evaluate(() => { document.activeElement.blur(); window.scrollTo(0, 0); });
  await page.screenshot({ path: '/tmp/daytrader-ui-desktop.png', fullPage: true, animations: 'disabled' });
  for (const width of [320, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 1000 });
    for (const name of ['depot', 'analysen', 'simulation', 'performance', 'import']) {
      await page.locator(`[data-page="${name}"]`).click();
      if (process.env.AXE_CORE_PATH && (width === 320 || width === 1440)) {
        await page.evaluate(readFileSync(process.env.AXE_CORE_PATH, 'utf8'));
        const audit = await page.evaluate(async () => await axe.run(document, { runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] } }));
        assert.deepEqual(audit.violations.map((v) => ({ id: v.id, description: v.description, nodes: v.nodes.map((n) => n.target) })), [], `Accessibility ${name} ${width}`);
      }
      const metrics = await page.evaluate(() => ({ viewport: window.innerWidth, width: document.documentElement.scrollWidth }));
      assert.ok(metrics.width <= metrics.viewport, `Horizontal overflow ${name} at ${width}: ${JSON.stringify(metrics)}`);
    }
  }
  await page.setViewportSize({ width: 320, height: 900 });
  await page.locator('[data-page="depot"]').click();
  await page.evaluate(() => { document.activeElement.blur(); window.scrollTo(0, 0); });
  await page.screenshot({ path: '/tmp/daytrader-ui-mobile.png', fullPage: true, animations: 'disabled' });
  await page.locator('#refresh').focus();
  await page.keyboard.press('Tab');
  assert.equal(await page.evaluate(() => document.activeElement.id), 'source-paper');
  assert.deepEqual(runtimeErrors, [], 'Browser JavaScript errors');
  assert.deepEqual(consoleErrors, [], 'Browser console / CSP errors');
  console.log('UI: 5 pages × 4 widths, real simulation, historical analysis, import commit/dedup, isolated depot, stale paper fill, keyboard focus, screenshots passed.');
})().catch((error) => { console.error(error); process.exitCode = 1; }).finally(async () => { if (browser) await browser.close(); server.kill('SIGTERM'); rmSync(directory, { recursive: true, force: true }); });
