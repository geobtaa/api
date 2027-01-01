import { afterEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { ConversationProvider } from '../../context/ConversationContext';
import { GeoportalChat } from '../../components/search/GeoportalChat';
import { routeQuestion, conversationParams } from '../../utils/conversation';
import type { GeoDocument } from '../../types/api';
vi.mock('../../services/api', () => ({ getVisitToken: () => 'test-visit' }));
afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.removeItem('btaa.research.v2');
  sessionStorage.removeItem('btaa.research.v3');
  sessionStorage.removeItem('btaa.research.v4');
  sessionStorage.removeItem('btaa.research.v5');
});

it('routes questions without affecting advanced, quoted or identifier searches', () => {
  const empty = new URLSearchParams();
  expect(routeQuestion('Show me maps', 'auto', empty)).toBe(true);
  expect(routeQuestion('Where are maps?', 'keyword', empty)).toBe(false);
  expect(
    routeQuestion('Show me maps', 'auto', new URLSearchParams('adv_q=[]'))
  ).toBe(false);
  for (const q of [
    '"show me maps"',
    'msn-id-1896',
    '10.1/23',
    'title:maps',
    'maps AND books',
  ]) {
    expect(routeQuestion(q, 'ask', empty)).toBe(false);
  }
});

it('limits selection to five and retries a failed turn with the same constraints', async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(new Response('{}', { status: 503 }))
    .mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          discovery: {
            records: [
              {
                id: 'early/roads',
                title: 'Early roads',
                url: '/resources/early%2Froads',
                reason: 'Date not listed.',
              },
            ],
            attempts: [],
          },
          status: 'results',
          search_url: '/search?q=roads',
        })
      )
    );
  vi.stubGlobal('fetch', api);
  const results = Array.from({ length: 6 }, (_, i) => ({
    id: String(i),
    attributes: { ogm: { dct_title_s: 'Record ' + i } },
  })) as GeoDocument[];
  render(
    <MemoryRouter initialEntries={['/search?q=roads']}>
      <ConversationProvider enabled>
        <GeoportalChat results={results} />
      </ConversationProvider>
    </MemoryRouter>
  );
  fireEvent.click(screen.getByRole('button', { name: /Select records/ }));
  for (const box of screen.getAllByRole('checkbox').slice(0, 5))
    fireEvent.click(box);
  expect(screen.getAllByRole('checkbox')[5]).toBeDisabled();
  fireEvent.click(screen.getByText('Show selected records'));
  await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument());
  fireEvent.click(screen.getByText('Retry'));
  await waitFor(() =>
    expect(screen.getByRole('status')).toHaveTextContent(
      '1 catalog record available.'
    )
  );
  expect(screen.getByRole('link', { name: 'Early roads' })).toHaveAttribute(
    'href',
    '/resources/early%2Froads'
  );
  expect(api.mock.calls[0][1].body).toBe(api.mock.calls[1][1].body);
  expect(JSON.parse(api.mock.calls[0][1].body)).toMatchObject({
    selected_ids: ['0', '1', '2', '3', '4'],
    search_params: 'q=roads',
  });
});

it('keeps all patron filter values and map coordinates when switching to chat', () => {
  const active = new URLSearchParams([
    ['include_filters[gbl_resourceClass_sm][]', 'Maps'],
    ['include_filters[gbl_resourceClass_sm][]', 'Web services'],
    ['include_filters[geo][top_left][lat]', '43.4'],
    ['include_filters[geo][top_left][lon]', '-97.6'],
    ['include_filters[geo][bottom_right][lat]', '42.1'],
    ['include_filters[geo][bottom_right][lon]', '-92.2'],
    ['include_filters[geo][relation]', 'within'],
    ['geo_label', 'Map area'],
    ['exclude_filters[dct_language_sm][]', 'French'],
    ['include_filter_operator', 'or'],
  ]);
  const source = new URLSearchParams(active);
  source.set('page', '3');
  expect(conversationParams(source).toString()).toBe(active.toString());
});

it('discards incompatible saved turns and restores a current draft', async () => {
  sessionStorage.setItem('btaa.research.v4', JSON.stringify({ draft: 'old' }));
  sessionStorage.setItem(
    'btaa.research.v5',
    JSON.stringify({ draft: 'current' })
  );
  render(
    <MemoryRouter initialEntries={['/ask']}>
      <ConversationProvider enabled>
        <GeoportalChat results={[]} />
      </ConversationProvider>
    </MemoryRouter>
  );
  await waitFor(() =>
    expect(screen.getByLabelText('Message Geoportal')).toHaveValue('current')
  );
  expect(sessionStorage.getItem('btaa.research.v4')).toBeNull();
});

it.each([0, 3])(
  'announces a result count of %i after a search',
  async (count) => {
    const records = Array.from({ length: count }, (_, i) => ({
      id: String(i),
      title: 'Record ' + i,
      url: '/resources/' + i,
      reason: 'Date not listed.',
    }));
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            status: count ? 'results' : 'empty',
            search_url: '/search?q=coast',
            message: count ? null : 'No public records found.',
            discovery: { records, attempts: [] },
          })
        )
      )
    );
    render(
      <MemoryRouter initialEntries={['/ask']}>
        <ConversationProvider enabled>
          <GeoportalChat results={[]} />
        </ConversationProvider>
      </MemoryRouter>
    );
    const region = screen.getByRole('status');
    expect(region).toHaveAttribute('aria-live', 'polite');
    expect(region).toHaveAttribute('aria-atomic', 'true');
    fireEvent.change(screen.getByLabelText('Message Geoportal'), {
      target: { value: 'Find coastal maps' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
    await waitFor(() =>
      expect(region).toHaveTextContent(
        count ? '3 catalog records available.' : 'No public records found.'
      )
    );
    expect(
      screen.getByRole('heading', { name: count + ' records' })
    ).toBeVisible();
  }
);
