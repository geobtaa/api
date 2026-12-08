import {
  fireEvent,
  render,
  screen,
  within,
  waitFor,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import { ActivitiesPage, SetActivityLog } from './Activities';

const contract = {
  activity_read: true,
  update: true,
  create: false,
  fields: {},
  activity_types: ['review', 'retire'],
};
const item = {
  activity_id: 'id',
  set_id: 'county',
  set_title: 'County maps',
  date: '2001-02-03',
  activity_type: 'review',
  notes: 'Field visit',
  new_records: 0,
  retired_records: null,
  lock_version: 1,
};
const ok = (value: unknown) => ({ ok: true, json: async () => value });
const page = (items: unknown[], offset = 0, total = items.length) => ({
  items,
  offset,
  limit: 25,
  total,
});
const click = (name: string) =>
  fireEvent.click(screen.getByRole('button', { name }));
const change = (name: string, value: string) =>
  fireEvent.change(screen.getByLabelText(name), { target: { value } });
afterEach(() => vi.unstubAllGlobals());

it('creates, edits and confirms deletion on the Set with explicit counts and historical dates', async () => {
  let rows: (typeof item)[] = [];
  const writes: RequestInit[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, options?: RequestInit) => {
      if (!options?.method) return ok(page(rows));
      writes.push(options);
      expect(url).toBe(
        '/api/v1/admin/sets/county/activities' +
          (options.method === 'POST' ? '' : '/id')
      );
      const values = JSON.parse(String(options.body));
      rows = options.method === 'DELETE' ? [] : [{ ...item, ...values }];
      return ok(item);
    })
  );
  render(
    <MemoryRouter>
      <SetActivityLog setId="county" contract={contract} />
    </MemoryRouter>
  );
  await screen.findByText('No activities recorded for this Set.');
  click('Add Activity');
  expect(screen.getByLabelText('Date')).toHaveValue(
    new Date().toLocaleDateString('en-CA')
  );
  change('Date', '2001-02-03');
  change('Activity Type', 'review');
  change('Notes', 'Field visit');
  change('New Records', '0');
  click('Save activity');
  await screen.findByText('Field visit');
  expect(JSON.parse(String(writes[0].body))).toEqual({
    date: item.date,
    activity_type: 'review',
    notes: 'Field visit',
    new_records: 0,
    retired_records: null,
  });
  click('Edit');
  change('Notes', 'Reviewed imagery');
  click('Save activity');
  await screen.findByText('Reviewed imagery');
  expect(JSON.parse(String(writes[1].body))).toMatchObject({
    lock_version: 1,
    notes: 'Reviewed imagery',
  });
  click('Delete');
  click('Cancel');
  expect(writes).toHaveLength(2);
  click('Delete');
  click('Confirm deletion');
  await screen.findByText('No activities recorded for this Set.');
  expect(writes[2].method).toBe('DELETE');
});

it('browses read-only activities by Set, type and inclusive date range with URL pagination', async () => {
  const fetch = vi.fn(async (url: string) => {
    if (url.endsWith('/contracts/sets')) return ok(contract);
    if (url.endsWith('/activities/sets'))
      return ok([{ set_id: 'county', title: 'County maps' }]);
    return ok(page([item], url.includes('offset=25') ? 25 : 0, 26));
  });
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter>
      <ActivitiesPage />
    </MemoryRouter>
  );
  const link = await screen.findByRole('link', { name: 'County maps' });
  expect(link).toHaveAttribute('href', '/sets/county');
  expect(
    screen.queryByRole('button', { name: 'Edit' })
  ).not.toBeInTheDocument();
  await screen.findByRole('option', { name: 'County maps' });
  change('Set', 'county');
  change('Activity Type', 'review');
  change('From', '2001-01-01');
  change('Through', '2001-12-31');
  change('Date order', 'asc');
  click('Apply filters');
  await screen.findByRole('link', { name: 'County maps' });
  click('Next');
  await waitFor(() =>
    expect(fetch.mock.calls.map(([url]) => url)).toContain(
      '/api/v1/admin/activities?set_id=county&activity_type=review&date_from=2001-01-01&date_to=2001-12-31&order=asc&offset=25&limit=25'
    )
  );
  const row = await screen.findByRole('row', { name: /Field visit/ });
  expect(within(row).getByText('0')).toBeInTheDocument();
  expect(within(row).getByText('—')).toBeInTheDocument();
});

it('keeps the draft and retry key after an uncertain save', async () => {
  const writes: RequestInit[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, options?: RequestInit) => {
      if (options?.method) {
        writes.push(options);
        if (writes.length === 1) throw new Error('offline');
        return ok(item);
      }
      return ok(page([]));
    })
  );
  render(
    <MemoryRouter>
      <SetActivityLog setId="county" contract={contract} />
    </MemoryRouter>
  );
  click('Add Activity');
  change('Activity Type', 'retire');
  change('Notes', 'Last review');
  click('Save activity');
  await screen.findByRole('alert');
  expect(screen.getByLabelText('Notes')).toHaveValue('Last review');
  click('Save activity');
  await screen.findByText('Activity saved.');
  expect(writes[0].headers).toEqual(writes[1].headers);
});
