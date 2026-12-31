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
    const panel = page.getByRole('region', { name: /Ask the Geoportal/ });
    await expect(panel).toBeVisible();
    await expect(panel.getByText('Why this matched')).toBeVisible();
    await panel.getByRole('button', { name: 'Hide' }).click();
    await expect(panel.getByText('Why this matched')).toBeHidden();
    await panel.getByRole('button', { name: 'Show', exact: true }).click();
    await panel.getByText('Why this matched').click();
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
      ).axe.run('section[aria-labelledby="ask-heading"]');
      return report.violations.map((item: { id: string }) => item.id);
    });
    expect(errors).toEqual([]);
    await panel.getByRole('button', { name: 'Before 1940' }).click();
    await expect(panel.getByText(/Earlier questions/)).toBeVisible();
    expect(turns[1].history).toHaveLength(1);
    expect(turns[1].history[0]).toMatchObject({
      visual_query: 'City illustration',
    });
    expect(turns[1].search_params).toContain('streetcar');
    await panel.getByRole('button', { name: 'New conversation' }).click();
    await expect(panel).not.toBeVisible();
    await page.getByLabel('Search mode').selectOption('keyword');
    await input.fill('Where are the maps?');
    await input.press('Enter');
    await expect(page).toHaveURL(/q=Where/);
    expect(turns).toHaveLength(2);
  });
}
