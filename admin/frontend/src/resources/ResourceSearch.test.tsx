import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import { ResourceList, ResourceDetail } from './ResourcePages';
import {
  readClauses,
  removeClause,
  suggestionContext,
  writeClauses,
} from './resourceQuery';

const ok = (data: unknown) => ({ ok: true, json: async () => data });
const contract = [
  { field: 'provider', label: 'Provider' },
  { field: 'place', label: 'Place' },
  { field: 'date_accessioned', label: 'Date Accessioned' },
  { field: 'imports', label: 'Import Batch' },
  { field: 'georeferenced', label: 'Georeferenced' },
];

function setup(params: Record<string, string> = {}) {
  const fetch = vi.fn(async (url: string) => {
    if (url.endsWith('/facets')) return ok(contract);
    if (url.includes('/facets/imports'))
      return ok({
        items: [
          {
            value: 'batch-1',
            label: 'Fall import',
            count: 22,
            timestamp: '2026-09-01T12:00:00Z',
          },
        ],
      });
    if (url.includes('/facets/'))
      return ok({
        items: [
          { value: 'York', label: 'York', count: 3 },
          { value: 'New York', label: 'New York', count: 2 },
        ],
      });
    return ok({
      items: [{ id: 'map', metadata: { dct_title_s: 'Map' } }],
      total: 26,
      limit: 25,
      offset: 0,
    });
  });
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter
      initialEntries={['/resources?' + new URLSearchParams(params)]}
    >
      <ResourceList />
    </MemoryRouter>
  );
  return fetch;
}

afterEach(() => vi.unstubAllGlobals());

function click(name: string) {
  fireEvent.click(screen.getByRole('button', { name }));
}
function change(input: HTMLElement, value: string) {
  fireEvent.change(input, { target: { value } });
}
function searchParams() {
  const request = vi
    .mocked(fetch)
    .mock.calls.map(([url]) => String(url))
    .filter((url) => url.includes('/resources?'))
    .at(-1);
  return new URL(request!, 'http://localhost').searchParams;
}
function link(name: string) {
  const href = screen.getByRole('link', { name }).getAttribute('href')!;
  return new URL(href, 'http://localhost').searchParams;
}

it('applies keyword and field rows together, restores edits, and keeps page, detail and exports in sync', async () => {
  const fetch = setup({ offset: '25' });
  await screen.findByText('Map');
  expect(screen.queryByRole('complementary')).toBeNull();
  expect(fetch.mock.calls.some(([url]) => url.includes('/facets/'))).toBe(
    false
  );
  change(screen.getByLabelText('Search keywords or Resource ID'), ' atlas ');
  click('Advanced Search');
  const fields = () => screen.getAllByLabelText('Field');
  change(fields()[0], 'title');
  change(screen.getByLabelText('Value'), 'road');
  click('Add Condition');
  change(fields()[1], 'place');
  change(screen.getAllByLabelText('Operator')[1], 'NOT');
  const input = screen.getByRole('combobox', { name: 'Value' });
  fireEvent.focus(input);
  change(input, 'Yo');
  await screen.findByRole('option', { name: 'York 3' });
  expect(
    fetch.mock.calls.some(
      ([url]) => url.includes('term=Yo') && url.includes('q=atlas')
    )
  ).toBe(true);
  fireEvent.keyDown(input, { key: 'ArrowDown' });
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(input).toHaveValue('York');
  expect(searchParams().get('filters')).toBeNull();
  click('Apply');
  const expected = JSON.stringify({
    adv_q: [
      { op: 'AND', f: 'title', q: 'road' },
      { op: 'NOT', f: 'place', q: 'York', exact: true },
    ],
  });
  await screen.findByText('Map');
  expect(link('Map').has('offset')).toBe(false);
  expect(
    screen.getByRole('group', { name: 'Active criteria' })
  ).toHaveTextContent('NOT Place: York');
  fireEvent.click(
    within(
      screen.getByRole('navigation', { name: 'Resource pagination top' })
    ).getByRole('button', { name: 'Next' })
  );
  await screen.findByText('Map');
  expect(link('Map').get('offset')).toBe('25');
  fireEvent.click(screen.getByLabelText('Select map'));
  click('Actions');
  expect(link('Export selected CSV').toString()).toBe('format=labels&ids=map');
  expect(link('Export selected Distributions CSV').toString()).toBe('ids=map');
  expect(link('Map').get('q')).toBe('atlas');
  expect(link('Map').get('filters')).toBe(expected);
  click('Edit Place: York');
  expect(screen.getAllByLabelText('Operator')[1]).toHaveValue('NOT');
  change(screen.getAllByLabelText('Operator')[1], 'OR');
  click('× Close');
  expect(searchParams().get('filters')).toBe(expected);
  click('Edit Title: road');
  change(screen.getAllByLabelText('Value')[0], 'lake');
  click('Apply');
  await screen.findByText('Map');
  expect(searchParams().get('filters')).toContain('lake');
  click('Remove Place: York');
  expect(searchParams().get('filters')).not.toContain('York');
  click('Clear all');
  expect(searchParams().get('filters')).toBeNull();
  expect(searchParams().get('q')).toBe('');
  await screen.findByText('Map');
});

it('uses the whole OR group for suggestion context and retains required rows and exclusions', async () => {
  const rows = [
    { op: 'AND', f: 'description', q: 'lake' },
    { op: 'AND', f: 'provider', q: 'P1' },
    { op: 'NOT', f: 'title', q: 'town' },
    { op: 'OR', f: 'place', q: 'York' },
  ];
  const fetch = setup({
    q: 'road',
    filters: JSON.stringify({ adv_q: rows }),
    set_id: 'county',
  });
  await screen.findByText('Map');
  click('Advanced Search');
  const input = screen.getAllByRole('combobox', { name: 'Value' })[1];
  change(input, '');
  fireEvent.focus(input);
  await screen.findByRole('listbox');
  await waitFor(() => {
    const url = fetch.mock.calls.find(([url]) =>
      url.includes('/facets/place')
    )?.[0];
    const params = new URL(url!, 'http://localhost').searchParams;
    expect(params.get('q')).toBe('road');
    expect(params.get('set_id')).toBe('county');
    expect(JSON.parse(params.get('filters')!)).toEqual({
      adv_q: [rows[0], rows[2]],
    });
  });
  fireEvent.keyDown(input, { key: 'Escape' });
  expect(screen.queryByRole('listbox')).toBeNull();
  click('Reset');
  expect(searchParams().get('q')).toBe('road');
  expect(searchParams().has('filters')).toBe(false);
  expect(searchParams().get('set_id')).toBe('county');
  await screen.findByText('Map');
});

it('supports recent import suggestions, inclusive ranges, and open-ended date edits', async () => {
  const fetch = setup();
  await screen.findByText('Map');
  click('Advanced Search');
  change(screen.getByLabelText('Field'), 'imports');
  fireEvent.focus(screen.getByRole('combobox', { name: 'Value' }));
  fireEvent.click(await screen.findByRole('option', { name: /Fall import/ }));
  expect(fetch.mock.calls.some(([url]) => url.includes('sort=recent'))).toBe(
    true
  );
  click('Add Condition');
  change(screen.getAllByLabelText('Field')[1], 'date_accessioned');
  change(screen.getByLabelText('From'), '2026-09-01');
  change(screen.getByLabelText('Through'), '2026-09-23');
  click('Apply');
  expect(JSON.parse(searchParams().get('filters')!)).toEqual({
    adv_q: [
      { op: 'AND', f: 'imports', q: 'batch-1', exact: true },
      {
        op: 'AND',
        f: 'date_accessioned',
        from: '2026-09-01',
        to: '2026-09-23',
      },
    ],
  });
  await screen.findByText('Map');
  click('Edit Date Accessioned: 2026-09-01 – 2026-09-23');
  change(screen.getByLabelText('From'), '');
  click('Apply');
  expect(JSON.parse(searchParams().get('filters')!).adv_q[1]).toEqual({
    op: 'AND',
    f: 'date_accessioned',
    to: '2026-09-23',
  });
  await screen.findByText('Map');
});

it('preserves legacy include-any groups and unmapped Source when editing or removing criteria', () => {
  const rows = readClauses(
    JSON.stringify({
      source: [''],
      provider: { include: ['A', 'B'], exclude: ['C'] },
      date_created: ['2026-09-01'],
    })
  );
  expect(JSON.parse(writeClauses(rows))).toEqual({
    adv_q: [
      { op: 'AND', f: 'source', q: '', exact: true },
      { op: 'AND', f: 'provider', q: 'A', exact: true },
      { op: 'OR', f: 'provider', q: 'B', exact: true },
      { op: 'NOT', f: 'provider', q: 'C', exact: true },
      { op: 'AND', f: 'date_created', from: '2026-09-01', to: '2026-09-01' },
    ],
  });
  expect(removeClause(rows, 1)[1].op).toBe('AND');
  expect(JSON.parse(suggestionContext(rows, 3)).adv_q).toHaveLength(4);
  expect(readClauses('null')).toEqual([]);
});

it('retains advanced filters in Resource detail return links', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      ok({
        id: 'map',
        set_id: 'lc',
        metadata: { dct_title_s: 'Map' },
        import_warnings: [],
        source_record: {},
      })
    )
  );
  const filters = JSON.stringify({
    adv_q: [{ op: 'NOT', f: 'provider', q: 'P1' }],
  });
  render(
    <MemoryRouter
      initialEntries={['/resources/map?' + new URLSearchParams({ filters })]}
    >
      <ResourceDetail />
    </MemoryRouter>
  );
  expect(link('← Resources').get('filters')).toEqual(filters);
});

it('allows keyword search and clearing malformed links when the field list fails', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      if (url.endsWith('/facets')) throw Error();
      return ok({ items: [], total: 0, limit: 25 });
    })
  );
  render(
    <MemoryRouter initialEntries={['/resources?filters=null']}>
      <ResourceList />
    </MemoryRouter>
  );
  click('Advanced Search');
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Metadata fields unavailable'
  );
  click('Clear all');
  expect(searchParams().has('filters')).toBe(false);
  await screen.findByText(/No Resources match/);
});

it('edits quick filters in place and leaves applied criteria intact until Apply', async () => {
  const filters = JSON.stringify({
    adv_q: [
      { op: 'AND', f: 'date_created', from: '2026-08-01' },
      { op: 'NOT', f: 'publication', q: 'retired', exact: true },
    ],
  });
  setup({ filters });
  await screen.findByText('Map');
  expect(
    within(screen.getByRole('group', { name: 'Quick filters' }))
      .getAllByRole('button')
      .map((button) => button.textContent)
  ).toEqual(['Import ID', 'Code', 'Date Range', 'Publication Status']);
  click('Date Range');
  expect(screen.getByLabelText('From')).toHaveValue('2026-08-01');
  change(screen.getByLabelText('Through'), '2026-08-31');
  click('Publication Status');
  expect(screen.getAllByLabelText('Field')).toHaveLength(2);
  expect(screen.getAllByLabelText('Operator')[1]).toHaveValue('NOT');
  change(screen.getByRole('combobox', { name: 'Value' }), 'draft');
  expect(searchParams().get('filters')).toBe(filters);
  click('Apply');
  await screen.findByText('Map');
  expect(JSON.parse(searchParams().get('filters')!)).toEqual({
    adv_q: [
      { op: 'AND', f: 'date_created', from: '2026-08-01', to: '2026-08-31' },
      { op: 'NOT', f: 'publication', q: 'draft' },
    ],
  });
});
