import { test, expect } from '@playwright/test';
import { readFile } from 'node:fs/promises';

// #600. Use the shipped custom element without requiring a map service or WebGL.
test('short feature tables have no false fade at fractional zoom', async ({
  page,
}) => {
  await page.route('**/*', async (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== 'http://localhost') return route.abort();
    if (url.pathname === '/') {
      return route.fulfill({
        contentType: 'text/html',
        body: '<!doctype html><body><script type="module" src="/ogm-attributes.js"></script></body>',
      });
    }
    if (!/^\/[\w.-]+\.js$/.test(url.pathname)) return route.abort();
    return route.fulfill({
      contentType: 'text/javascript',
      body: await readFile(
        'node_modules/ogm-viewer/dist/components' + url.pathname
      ),
    });
  });
  await page.goto('http://localhost/');
  for (const count of [3, 22]) {
    for (const zoom of [0.75, 1]) {
      await test.step(`${count} fields at ${zoom * 100}%`, async () => {
        await page.evaluate(
          async ({ count, zoom }) => {
            await customElements.whenDefined('ogm-attributes');
            const properties: Record<string, string | number> = {
              OBJECTID: 1,
              DATE: 1800,
              NAME: 'Thibet',
            };
            for (let i = 3; i < count; i++) properties['Field ' + i] = i;
            const attrs = document.createElement('ogm-attributes');
            Object.assign(attrs, {
              features: [
                {
                  type: 'Feature',
                  properties,
                  geometry: { type: 'Point', coordinates: [0, 0] },
                },
              ],
            });
            document.body.style.zoom = String(zoom);
            document.body.replaceChildren(attrs);
          },
          { count, zoom }
        );
        const rows = page.locator('ogm-attributes .attribute-table tr');
        await expect(rows).toHaveCount(count);
        const scroller = page.locator('ogm-attributes wa-scroller');
        const content = scroller.locator('#content');
        const bottom = scroller.locator('#end-shadow');
        await expect(content).toBeVisible();
        if (count === 3) {
          await expect(rows.last()).toContainText('Thibet');
          await expect(rows.last()).toBeInViewport({ ratio: 0.98 });
          // A table that fits can omit the shadow entirely.
          await expect
            .poll(() =>
              scroller.evaluate((host) => {
                const shadow = host.shadowRoot?.getElementById('end-shadow');
                return shadow ? Number(getComputedStyle(shadow).opacity) : 0;
              })
            )
            .toBe(0);
        } else {
          await expect(bottom).toHaveCSS('opacity', '1');
          await content.evaluate((el) => {
            el.scrollTop = el.scrollHeight;
          });
          await expect(scroller.locator('#start-shadow')).toHaveCSS(
            'opacity',
            '1'
          );
          await expect(bottom).toHaveCSS('opacity', '0');
        }
      });
    }
  }
});
