import { test, expect } from '@playwright/test';

for (const width of [390, 1366]) {
  test('Conversational search at ' + width + 'px', async ({ page }) => {
    await page.setViewportSize({ width, height: 860 });
    const notice =
      'To limit results by date, type, format or access, use Edit filters.';
    const turns: Array<{
      message: string;
      search_params: string;
      history: unknown[];
    }> = [];
    await page.route(/\/(?:suggest|places\/suggest|map\/h3)(?:\?|$)/, (r) =>
      r.fulfill({ json: { data: [] } })
    );
    await page.route('**/search/results**', (route) =>
      route.fulfill({
        json: {
          meta: {
            query: '',
            spellingSuggestions: ['births eye'],
            totalCount: 0,
            totalPages: 0,
            currentPage: 1,
            perPage: 10,
          },
          data: [],
          included: [],
        },
      })
    );
    await page.route('**/search/conversation', (route) => {
      turns.push(route.request().postDataJSON());
      return route.fulfill({
        json: {
          status: 'results',
          message: turns.length === 2 ? notice : null,
          discovery: {
            records: [
              {
                id: 'id',
                title: 'Streetcar map',
                url: '/resources/id',
                reason: 'Date not listed.',
              },
            ],
            attempts: [
              {
                term: 'streetcar',
                hits: turns.length === 1 ? 2187 : 1,
                filters: [['include_filters[gbl_resourceClass_sm][]', 'Maps']],
              },
            ],
          },
          search_url:
            '/search?q=streetcar&include_filters%5Bgbl_resourceClass_sm%5D%5B%5D=Maps',
        },
      });
    });
    await page.goto('/search?view=list', { waitUntil: 'domcontentloaded' });
    await expect(page.getByText('No search results found')).toBeVisible({
      timeout: 30000,
    });
    const input = page.getByRole('searchbox', { name: 'Search input' });
    await input.fill('Show me streetcar maps');
    await expect(
      page.getByRole('button', { name: 'Ask the Geoportal' })
    ).toBeVisible({ timeout: 15000 });
    await input.press('Enter');
    const panel = page.getByRole('main', { name: /Geoportal Chat/ });
    await expect(panel).toBeVisible();
    const brand = page.getByRole('link', { name: /BTAA Geoportal Logo/ });
    await expect(brand).toBeVisible();
    await expect(brand).toHaveAttribute('href', '/');
    await expect(brand.getByRole('img')).toHaveJSProperty('complete', true);
    expect(
      await brand
        .getByRole('img')
        .evaluate((img) => (img as HTMLImageElement).naturalWidth)
    ).toBeGreaterThan(0);
    if (width === 390) {
      await page.getByRole('button', { name: 'Open menu' }).click();
      const menu = page.getByRole('dialog', { name: 'Navigation menu' });
      await expect(menu.getByRole('link', { name: 'Help' })).toBeVisible();
      await menu.getByRole('button', { name: 'Close menu' }).click();
    } else {
      await expect(
        page
          .locator('header nav:visible')
          .first()
          .getByRole('link', { name: 'Help' })
      ).toBeVisible();
    }
    await expect(page).toHaveURL(/\/ask\?/);
    await expect(page.getByRole('searchbox')).toHaveCount(0);
    await expect(
      panel.getByRole('link', { name: 'Streetcar map' })
    ).toHaveAttribute('href', '/resources/id');
    await expect(page.locator('.geo-chat [role="status"]')).toHaveText(
      '1 catalog record available.'
    );
    await expect(page).toHaveURL(/q=streetcar/);
    await panel.getByText('Search terms and filters').click();
    await expect(panel.getByText(/2,187 matches/)).toBeVisible();
    await expect(page.getByText('births eye')).toHaveCount(0);
    expect(page.url()).not.toContain('Show');
    expect(await panel.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(
      true
    );
    await page.addScriptTag({ path: 'node_modules/axe-core/axe.min.js' });
    const errors = await page.evaluate(async () => {
      const report = await (
        window as typeof window & {
          axe: {
            run: (
              selector: string
            ) => Promise<{ violations: { id: string }[] }>;
          };
        }
      ).axe.run('.geo-chat');
      return report.violations.map((item: { id: string }) => item.id);
    });
    expect(errors).toEqual([]);
    await page.getByLabel('Message Geoportal').fill('Before 1940');
    await page.getByLabel('Message Geoportal').press('Enter');
    await expect(panel.getByRole('article')).toHaveCount(2);
    await expect(panel.getByText('Show me streetcar maps')).toBeVisible();
    await expect(
      panel.getByRole('article').last().getByText(notice, { exact: true })
    ).toBeVisible();
    await expect(page.locator('.geo-chat [role="status"]')).toHaveText(
      '1 catalog record available. ' + notice
    );
    await expect(
      panel.getByRole('region', { name: 'Catalog records' })
    ).toHaveCount(2);
    await expect(page.getByLabel('Message Geoportal')).toBeInViewport();
    expect(turns[1].history).toHaveLength(1);
    expect(turns[1].history[0]).toEqual({
      question: 'Show me streetcar maps',
      recommendation_ids: ['id'],
    });
    expect(JSON.stringify(turns[1].history)).not.toContain('data:image');
    expect(turns[1].search_params).toContain('streetcar');
    await page.getByLabel('Message Geoportal').fill('Compare those maps');
    await page.getByRole('link', { name: /Results/ }).click();
    await expect(page).toHaveURL(/\/search\?.*streetcar/);
    await page.getByRole('link', { name: 'Back to chat' }).click();
    await expect(page.getByLabel('Message Geoportal')).toHaveValue(
      'Compare those maps'
    );
    await expect(panel.getByRole('article')).toHaveCount(2);
    await page.getByRole('button', { name: 'New conversation' }).click();
    await expect(panel.getByText('What are you looking for?')).toBeVisible();
    await expect(page.getByLabel('Message Geoportal')).toHaveValue('');
    await page.getByRole('link', { name: 'Catalog' }).click();
    await page.getByLabel('Search mode').selectOption('keyword');
    await input.fill('Where are the maps?');
    await input.press('Enter');
    await expect(page).toHaveURL(/q=Where/);
    expect(turns).toHaveLength(2);
  });
}

test('Streaming discovery survives reload and clears the tab', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const requests: Record<string, unknown>[] = [];
  const results: string[] = [];
  await page.route('**/search/results**', (r) => {
    results.push(r.request().url());
    return r.fulfill({
      json: { meta: { totalCount: 2 }, data: [], included: [] },
    });
  });
  await page.route('**/search/conversation', (r) => {
    requests.push(r.request().postDataJSON());
    const reply = {
      status: 'results',
      search_url: '/search?q=elevation',
      discovery: {
        records: [
          {
            id: 'a',
            title: 'Elevation guide',
            url: '/resources/a',
            reason: 'Date not listed.',
          },
        ],
        attempts: [],
      },
      research: {
        topic: 'elevation',
        classes: [],
        years: [],
        references: [],
        place: '',
      },
    };
    return r.fulfill({
      contentType: 'text/event-stream',
      body: 'event: records\ndata: ' + JSON.stringify(reply) + '\n\n',
    });
  });
  await page.goto('/ask', { waitUntil: 'domcontentloaded' });
  const input = page.getByLabel('Message Geoportal');
  await expect(input).toBeEditable({ timeout: 30000 });
  await input.fill('Show me elevation data');
  await page.getByRole('button', { name: 'Send message' }).click();
  await expect(
    page.getByRole('article').getByText(/Elevation guide/)
  ).toBeVisible();
  await expect
    .poll(() => results.some((u) => u.includes('q=elevation')))
    .toBe(true);
  await input.fill('What about Iowa?');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(input).toHaveValue('What about Iowa?');
  await expect(
    page.getByRole('link', { name: 'Elevation guide' })
  ).toBeVisible();
  await page.getByRole('button', { name: 'Send message' }).click();
  await expect.poll(() => requests.length).toBe(2);
  expect(requests[1].research).toMatchObject({ topic: 'elevation' });
  await page.getByRole('button', { name: 'New conversation' }).click();
  await expect(page.getByRole('article')).toHaveCount(0);
  await expect
    .poll(() => page.evaluate(() => sessionStorage.getItem('btaa.research.v5')))
    .toBeNull();
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(input).toBeEditable();
  await expect(input).toHaveValue('');
  await expect(page.getByRole('article')).toHaveCount(0);
});

test('Stop search aborts the stream while the search is in progress', async ({
  page,
}) => {
  await page.addInitScript(() => {
    const original = window.fetch.bind(window);
    let requests = 0;
    window.fetch = async (input, init) => {
      if (input !== '/search/conversation') return original(input, init);
      document.body.dataset.streamRequests = String(++requests);
      const stream = new ReadableStream({
        start(controller) {
          controller.enqueue(
            new TextEncoder().encode('event: progress\ndata: {}\n\n')
          );
          init?.signal?.addEventListener('abort', () => {
            document.body.dataset.streamAborted = 'true';
            controller.error(new DOMException('Aborted', 'AbortError'));
          });
        },
      });
      return new Response(stream, {
        headers: { 'Content-Type': 'text/event-stream' },
      });
    };
  });
  await page.goto('/ask', { waitUntil: 'domcontentloaded' });
  const input = page.getByLabel('Message Geoportal');
  await input.fill('Elevation');
  await page.getByRole('button', { name: 'Send message' }).click();
  await expect(page.locator('.gc-thinking')).toBeVisible();
  await page.getByRole('button', { name: 'Stop search' }).click();
  await expect(page.locator('body')).toHaveAttribute(
    'data-stream-aborted',
    'true'
  );
  await expect(page.locator('body')).toHaveAttribute(
    'data-stream-requests',
    '1'
  );
  await expect(input).toHaveValue('Elevation');
  await expect(page.locator('.gc-thinking')).toHaveCount(0);
});

test('Discovery announces records and shows editable filters', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route('**/search/results**', (r) =>
    r.fulfill({ json: { meta: { totalCount: 1 }, data: [], included: [] } })
  );
  await page.addInitScript(() => {
    const original = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      if (input !== '/search/conversation') return original(input, init);
      const record = {
        id: 'one',
        title: 'Shoreline survey',
        url: '/resources/one',
        reason: 'Date not listed.',
      };
      const fixed = ['include_filters[gbl_resourceClass_sm][]', 'Maps'];
      const format = ['include_filters[dct_format_s.keyword][]', 'PDF'];
      const start = ['include_filters[year_range][start]', '1930'];
      const end = ['include_filters[year_range][end]', '1939'];
      const discovery = {
        records: [record],
        attempts: [
          {
            term: 'shore',
            hits: 1,
            filters: [fixed, format, start, end],
          },
        ],
      };
      const reply = {
        discovery,
        status: 'results',
        search_url: '/search?q=shore',
      };
      const stream = new ReadableStream({
        start(controller) {
          function send(event: string, data: unknown) {
            controller.enqueue(
              new TextEncoder().encode(
                'event: ' + event + '\ndata: ' + JSON.stringify(data) + '\n\n'
              )
            );
          }
          send('records', reply);
          controller.close();
        },
      });
      return new Response(stream, {
        headers: { 'Content-Type': 'text/event-stream' },
      });
    };
  });
  await page.goto('/ask', { waitUntil: 'domcontentloaded' });
  await page.getByLabel('Message Geoportal').fill('Shore');
  await page.getByRole('button', { name: 'Send message' }).click();
  const records = page.getByRole('region', { name: 'Catalog records' });
  await expect(
    records.getByRole('link', { name: 'Shoreline survey' })
  ).toHaveAttribute('href', '/resources/one');
  await expect(records.getByText('Date not listed.')).toBeVisible();
  await expect(page.locator('.geo-chat [aria-live="polite"]')).toHaveText(
    '1 catalog record available.'
  );
  await expect(page.getByRole('button', { name: 'Stop search' })).toHaveCount(
    0
  );
  await records.getByText('Search terms and filters').click();
  await expect(records.getByText('PDF').first()).toBeVisible();
  await expect(records.getByText('From 1930')).toBeVisible();
  await expect(records.getByText('Through 1939')).toBeVisible();
  const edits = records.getByRole('link', {
    name: 'Edit filters for this search',
  });
  await expect(edits).toHaveCount(1);
  await expect(edits.first()).toHaveAttribute('href', /1930.*1939/);
  await expect(edits.first()).toHaveAttribute('href', /Maps.*PDF/);
  await expect(records).toHaveCount(1);
  await expect(records.getByText('Date not listed.')).toBeVisible();
  expect(await records.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(
    true
  );
});
