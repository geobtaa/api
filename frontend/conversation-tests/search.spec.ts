import { test, expect } from '@playwright/test';

for (const width of [390, 1366]) {
  test('Conversational search at ' + width + 'px', async ({ page }) => {
    await page.setViewportSize({ width, height: 860 });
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
          status: 'answered',
          total_count: turns.length === 1 ? 2187 : 1,
          search_note: 'I searched for related terms with the same filters.',
          answer: 'A Minneapolis map shows streetcar lines. [1]',
          search_url:
            '/search?q=streetcar&include_filters%5Bgbl_resourceClass_sm%5D%5B%5D=Maps',
          citations: [
            {
              id: 'id',
              title: 'Streetcar map',
              field: 'dct_title_s',
              url: '/resources/id',
              excerpt: 'The 1913 map shows streetcar lines.',
            },
          ],
          suggestions: ['Before 1940'],
          dictionary_matches: [],
          visual_query: 'City illustration',
          visual_matches: [
            {
              id: 'map',
              title: 'City panorama',
              url: '/resources/map',
              period: '1913',
              preview:
                'data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=',
              description: 'An oblique view of a river.',
            },
          ],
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
    await panel.getByText('Sources (1)').click();
    await expect(
      panel.getByText('The 1913 map shows streetcar lines.')
    ).toBeVisible();
    await expect(page).toHaveURL(/q=streetcar/);
    await expect(panel.getByText(/related terms/)).toBeVisible();
    await expect(panel.getByText('City panorama')).toBeVisible();
    await panel.getByText('AI image description').click();
    await expect(panel.getByText('An oblique view of a river.')).toBeVisible();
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
    await panel.getByRole('button', { name: 'Before 1940' }).click();
    await expect(panel.getByRole('article')).toHaveCount(2);
    await expect(panel.getByText('Show me streetcar maps')).toBeVisible();
    await expect(panel.getByRole('link', { name: '2,187 maps' })).toBeVisible();
    await expect(
      panel.getByRole('link', { name: '1 map', exact: true })
    ).toBeVisible();
    await expect(panel.getByText('Sources (1)')).toHaveCount(2);
    await expect(page.getByLabel('Message Geoportal')).toBeInViewport();
    expect(turns[1].history).toHaveLength(1);
    expect(turns[1].history[0]).toMatchObject({
      visual_query: 'City illustration',
      visual_ids: ['map'],
      citation_ids: ['id'],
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

test('Public catalog thumbnails stay with their citation on a phone', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const preview = 'data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=';
  await page.route('**/search/results**', (r) =>
    r.fulfill({ json: { meta: { totalCount: 2 }, data: [], included: [] } })
  );
  await page.route('**/search/conversation', (r) =>
    r.fulfill({
      json: {
        status: 'answered',
        answer:
          'The 1832 survey covers the lake. [1]\nThis highway follows its shore. [2]',
        citations: [
          {
            id: 'lake',
            title: 'Lake Superior',
            preview,
            url: '/resources/lake',
            field: 'dct_title_s',
            excerpt: 'Lake Superior',
          },
          {
            id: 'road',
            title: 'Highway',
            preview: null,
            url: '/resources/road',
            field: 'dct_title_s',
            excerpt: 'Highway',
          },
        ],
        total_count: 105,
        search_url:
          '/search?q=Lake+Superior&include_filters%5Bgbl_resourceClass_sm%5D%5B%5D=Maps&include_filters%5Byear_range%5D%5Bend%5D=1959',
        visual_matches: [],
        suggestions: [],
        dictionary_matches: [],
      },
    })
  );
  await page.goto('/ask', { waitUntil: 'domcontentloaded' });
  await expect(page.getByLabel('Message Geoportal')).toBeEditable({
    timeout: 30000,
  });
  await page
    .getByLabel('Message Geoportal')
    .fill('I’m looking for Lake Superior maps before 1960');
  await page.getByRole('button', { name: 'Send message' }).click();
  const article = page.getByRole('article');
  const count = article.getByRole('link', { name: '105 maps' });
  await expect(count).toBeInViewport();
  await expect(count).toHaveAttribute(
    'href',
    /Lake\+Superior.*1959.*view=list/
  );
  await expect(article.getByText(/Here are 2 to explore/)).toBeVisible();
  const link = article.getByRole('link', {
    name: 'Open previewed record, Lake Superior',
  });
  await expect(link).toHaveAttribute('href', '/resources/lake');
  await expect(link).toBeInViewport();
  await expect(article.locator('img')).toHaveCount(1);
  await expect(link.locator('img')).toHaveJSProperty('naturalWidth', 1);
  await expect(
    article.getByRole('link', { name: 'Source 2, Highway' })
  ).toBeVisible();
  await expect(article.getByText('More from the catalog')).toHaveCount(0);
});
