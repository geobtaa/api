import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { once } from 'node:events';
import test from 'node:test';
import { chromium } from '@playwright/test';

test(
  'a returning visitor can recover from failed and stalled navigations',
  { timeout: 45000 },
  async (t) => {
    const scripts = new Map();
    for (const name of ['sw.js', 'registerSW.js', 'offline-brand.js']) {
      scripts.set(
        '/' + name,
        await readFile(new URL('../public/' + name, import.meta.url))
      );
    }
    let connection = 'online';
    const server = createServer((req, res) => {
      const path = new URL(req.url, 'http://localhost').pathname;
      if (scripts.has(path)) {
        res
          .writeHead(200, { 'Content-Type': 'text/javascript' })
          .end(scripts.get(path));
      } else if (path === '/resources/example' && connection === 'stalled') {
        // Leave the socket open without sending headers.
        return;
      } else if (path === '/resources/example' && connection === 'failed') {
        req.socket.destroy();
      } else if (path === '/catalog/example') {
        res.writeHead(301, { Location: '/resources/example' }).end();
      } else if (path === '/help') {
        res
          .writeHead(503, { 'Content-Type': 'text/html' })
          .end('Scheduled maintenance');
      } else {
        res.writeHead(200, {
          'Content-Type': 'text/html',
          'Cache-Control': 'no-store',
        });
        res.end('<h1>Online</h1><script src="/registerSW.js"></script>');
      }
    });
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    t.after(() => {
      server.closeAllConnections();
      return new Promise((resolve) => server.close(resolve));
    });
    const browser = await chromium.launch({
      channel: process.env.PLAYWRIGHT_CHANNEL,
    });
    t.after(() => browser.close());
    const page = await browser.newPage();
    const origin = 'http://127.0.0.1:' + server.address().port;
    await page.goto(origin);
    await page.waitForFunction(
      () => navigator.serviceWorker.controller !== null
    );

    await page.goto(origin + '/catalog/example');
    assert.equal(page.url(), origin + '/resources/example');
    const maintenance = await page.goto(origin + '/help');
    assert.equal(maintenance.status(), 503);
    assert.match(await maintenance.text(), /Scheduled maintenance/);
    const api = await page.goto(origin + '/api/v1/search');
    assert.equal(api.fromServiceWorker(), false);

    const target = origin + '/resources/example?view=map#details';
    for (const failure of ['failed', 'stalled']) {
      connection = failure;
      const response = await page.goto(target, { timeout: 12000 });
      assert.equal(response.status(), 503);
      assert.equal(response.fromServiceWorker(), true);
      assert.equal(
        await page.locator('h1').innerText(),
        'We’re down for a bit on our end.'
      );

      const logo = page.getByRole('img', { name: 'Big Ten Academic Alliance' });
      assert.ok(
        await logo.evaluate((image) => image.complete && image.naturalWidth > 0)
      );
      assert.match(
        await page.locator('main p').innerText(),
        /Sorry for the inconvenience/
      );

      const retry = page.getByRole('button', { name: 'Try again' });
      connection = 'online';
      await Promise.all([page.waitForNavigation(), retry.click()]);
      assert.equal(await page.locator('h1').innerText(), 'Online');
      assert.equal(page.url(), target);
      await page.goto(origin);
    }
  }
);
