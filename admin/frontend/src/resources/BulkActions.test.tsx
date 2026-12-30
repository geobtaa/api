import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import App from '../App';
import contract from './editor.contract.fixture.json';

const base = '/api/v1/admin/resource-bulk-actions';
const ok = (data: unknown) => ({ ok: true, json: async () => data });
function setup(
  path: string,
  allowed = true,
  details: Record<string, unknown> = {}
) {
  const posts: {
    url: string;
    body: unknown;
    headers: HeadersInit | undefined;
  }[] = [];
  const applied = new Set<string>();
  function summary(id: string) {
    return {
      id,
      selection_id: 'saved',
      reverts: id === 'undo' ? 'edit' : null,
      actor_name: 'Staff member',
      created_at: '2026-11-19T14:00:00Z',
      applied_at: applied.has(id) ? '2026-11-19T15:00:00Z' : null,
      applied_by: applied.has(id) ? 'Staff member' : null,
      field_labels: {
        dct_publisher_sm: 'Publisher',
        schema_provider_s: 'Provider',
      },
    };
  }
  let failPreview = true;
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === 'POST' || options?.method === 'PUT') {
      posts.push({
        url,
        body: options.body ? JSON.parse(String(options.body)) : null,
        headers: options.headers,
      });
      if (url.endsWith('/selections')) {
        const { ids } = JSON.parse(String(options.body));
        return ok(
          ids
            ? { selection_id: 'checked', total: ids.length }
            : { selection_id: 'saved', total: 30 }
        );
      }
      if (url === base) {
        if (failPreview) {
          failPreview = false;
          throw new Error('offline');
        }
        return ok({ id: 'edit' });
      }
      if (url.endsWith('/reversions')) return ok({ id: 'undo' });
      const id = url.split('/').at(-2)!;
      applied.add(id);
      return ok({ id });
    }
    if (url.includes('/contracts/resources'))
      return ok({ ...contract, can_bulk_edit: allowed });
    if (url.startsWith(base + '?'))
      return ok({ items: [summary('edit')], total: 1, offset: 0, limit: 25 });
    if (url.startsWith(base + '/')) {
      const id = url.slice(base.length + 1).split('?')[0];
      if (details[id]) return ok(details[id]);
      const status = applied.has(id) ? 'changed' : 'ready';
      return ok({
        ...summary(id),
        items: [
          {
            resource_id: 'map/1',
            publication_state: 'published',
            before_version: id === 'undo' ? 2 : 1,
            after_version: applied.has(id) ? 2 : null,
            status,
            changes: {
              schema_provider_s: {
                before: id === 'undo' ? 'New provider' : null,
                after: id === 'undo' ? null : 'New provider',
              },
            },
          },
        ],
        totals: { [status]: 30 },
        total: 30,
        offset: Number(
          new URL(url, 'https://local').searchParams.get('offset')
        ),
        limit: 25,
      });
    }
    if (url.includes('facets')) return ok([]);
    return ok({
      can_select: true,
      can_bulk_edit: allowed,
      items: ['map/1', 'map/2', 'map/3'].map((id) => ({
        id,
        metadata: { dct_title_s: id },
        publication_state: 'draft',
      })),
      total: 30,
      offset: 0,
      limit: 25,
    });
  });
  vi.stubGlobal('fetch', fetch);
  render(
    <RouterProvider
      router={createMemoryRouter([{ path: '*', element: <App /> }], {
        initialEntries: [path],
      })}
    />
  );
  return { posts, fetch };
}
afterEach(() => vi.unstubAllGlobals());

it('snapshots the filtered results, previews multiple fields, confirms, and reverts from history', async () => {
  const filters = JSON.stringify({ provider: ['Old provider'] });
  const { posts, fetch } = setup(
    '/resources?' + new URLSearchParams({ q: 'maps', filters })
  );
  fireEvent.click(
    await screen.findByRole('checkbox', { name: 'Select map/1' })
  );
  expect(
    screen.getByRole('link', { name: 'Bulk edit history' })
  ).toHaveAttribute('href', '/resource-bulk-actions');
  fireEvent.click(
    screen.getByRole('button', { name: 'Select all 30 matches' })
  );
  await screen.findByText('All 30 selected');
  fireEvent.click(screen.getByRole('button', { name: 'Actions' }));
  fireEvent.click(screen.getByRole('button', { name: 'Edit metadata' }));
  expect(posts[0].body).toEqual({
    q: 'maps',
    set_id: null,
    filters: JSON.parse(filters),
  });
  const fields = await screen.findByLabelText('Add a field');
  fireEvent.change(fields, { target: { value: 'dct_publisher_sm' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add publisher' }));
  fireEvent.change(screen.getByLabelText('Publisher 1'), {
    target: { value: 'Library' },
  });
  fireEvent.change(fields, { target: { value: 'schema_provider_s' } });
  fireEvent.change(screen.getByLabelText('New institutional holdings'), {
    target: { value: 'New provider' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Preview changes' }));
  await waitFor(() => expect(screen.getByRole('alert')).toHaveFocus());
  fireEvent.click(screen.getByRole('button', { name: 'Preview changes' }));
  expect(
    await screen.findByRole('heading', { name: 'Preview bulk edit' })
  ).toBeVisible();
  expect(posts[1].headers).toEqual(posts[2].headers);
  expect(posts[2].body).toEqual({
    selection_id: 'saved',
    values: {
      dct_publisher_sm: ['Library'],
      schema_provider_s: 'New provider',
    },
    clear_fields: [],
  });
  expect(screen.getByText('Published')).toBeVisible();
  expect(screen.getByText('Before: Not supplied')).toBeVisible();
  expect(screen.getByRole('link', { name: 'map/1' })).toHaveAttribute(
    'href',
    '/resources/~bWFwLzE'
  );
  fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  await waitFor(() =>
    expect(fetch).toHaveBeenCalledWith(
      expect.stringContaining('offset=25'),
      expect.anything()
    )
  );
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Confirm changes to 30 Resources',
    })
  );
  expect(await screen.findByText('After: New provider')).toBeVisible();
  fireEvent.click(screen.getByRole('link', { name: '← Bulk edit history' }));
  fireEvent.click(await screen.findByRole('link', { name: /Edit ·/ }));
  fireEvent.click(
    await screen.findByRole('button', { name: 'Preview revert' })
  );
  expect(
    await screen.findByRole('heading', { name: 'Preview revert' })
  ).toBeVisible();
  expect(screen.getByText('Proposed: Not supplied')).toBeVisible();
  fireEvent.click(
    screen.getByRole('button', { name: 'Confirm revert for 30 Resources' })
  );
  expect(await screen.findByText('After: Not supplied')).toBeVisible();
  expect(
    posts.filter((p) => p.url.endsWith('/confirmation')).map((p) => p.body)
  ).toEqual([{ confirmed: true }, { confirmed: true }]);
});

it('opens a separate bulk edit for exactly the checked rows even after saving all matches', async () => {
  const filters = { provider: ['Old provider'] };
  const { posts } = setup(
    '/resources?' +
      new URLSearchParams({
        q: 'maps',
        set_id: 'county',
        filters: JSON.stringify(filters),
      })
  );
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Select all 30 matches',
    })
  );
  await screen.findByText('All 30 selected');
  expect(screen.getByRole('checkbox', { name: 'Select map/2' })).toBeChecked();
  fireEvent.click(screen.getByRole('button', { name: 'Clear selection' }));
  fireEvent.click(
    screen.getByRole('checkbox', { name: 'Select all Resources on this page' })
  );
  expect(screen.getByText('3 selected')).toBeVisible();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select map/2' }));
  fireEvent.click(screen.getByRole('button', { name: 'Actions' }));
  fireEvent.click(screen.getByRole('button', { name: 'Edit metadata' }));
  expect(
    await screen.findByRole('link', { name: '← Saved selection' })
  ).toHaveAttribute('href', '/resources/selections/checked');
  const criteria = { q: 'maps', set_id: 'county', filters };
  expect(posts.map((p) => p.body)).toEqual([
    criteria,
    { ...criteria, ids: ['map/1', 'map/3'] },
  ]);
});

it('uses a new retry key if the checked IDs change after a failed request', async () => {
  const { fetch } = setup('/resources');
  const one = await screen.findByRole('checkbox', { name: 'Select map/1' });
  fireEvent.click(one);
  fetch.mockRejectedValueOnce(new Error('offline'));
  fireEvent.click(screen.getByRole('button', { name: 'Actions' }));
  fireEvent.click(screen.getByRole('button', { name: 'Edit metadata' }));
  await screen.findByRole('alert');
  fireEvent.click(one);
  expect(
    screen.queryByRole('button', { name: 'Actions' })
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select map/2' }));
  fireEvent.click(screen.getByRole('button', { name: 'Actions' }));
  fireEvent.click(screen.getByRole('button', { name: 'Edit metadata' }));
  await screen.findByRole('heading', { name: 'Bulk edit Resources' });
  const requests = fetch.mock.calls
    .filter(([url]) => url.endsWith('/selections'))
    .map(([, init]) => init!);
  expect(requests.map((req) => JSON.parse(String(req.body)).ids)).toEqual([
    ['map/1'],
    ['map/2'],
  ]);
  expect(new Headers(requests[1].headers).get('Idempotency-Key')).not.toBe(
    new Headers(requests[0].headers).get('Idempotency-Key')
  );
});

it('distinguishes clearing a field from replacing it, and protects unfinished edits', async () => {
  const { posts } = setup('/resources/selections/saved/bulk-edit');
  const fields = await screen.findByLabelText('Add a field');
  fireEvent.change(fields, { target: { value: 'schema_provider_s' } });
  fireEvent.click(screen.getByLabelText('Clear institutional holdings'));
  expect(
    screen.queryByLabelText('New institutional holdings')
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('link', { name: '← Saved selection' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Keep editing' }));
  fireEvent.click(screen.getByRole('button', { name: 'Preview changes' }));
  await screen.findByRole('alert');
  expect(posts[0].body).toEqual({
    selection_id: 'saved',
    values: {},
    clear_fields: ['schema_provider_s'],
  });
});
it('denies the editor on a direct visit without bulk permission', async () => {
  setup('/resources/selections/saved/bulk-edit', false);
  expect(
    await screen.findByText('Bulk edit permission is required.')
  ).toBeVisible();
  expect(screen.queryByLabelText('Add a field')).not.toBeInTheDocument();
});

it('keeps edit history separate and shows selection commands only for the current scope', async () => {
  const { posts } = setup('/resources');
  const history = await screen.findByRole('link', {
    name: 'Bulk edit history',
  });
  const primary = screen.getByRole('checkbox', {
    name: 'Select all Resources on this page',
  });
  const menu = () => screen.queryByRole('button', { name: 'Actions' });
  expect(menu()).toBeNull();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select map/1' }));
  expect(primary).toBePartiallyChecked();
  expect(screen.getByText('1 selected')).toBeVisible();
  expect(screen.queryByText('Edit metadata')).toBeNull();
  fireEvent.click(menu()!);
  const group = (name: string) => within(screen.getByRole('group', { name }));
  expect(group('Resource Updates').getByText('Edit metadata')).toBeVisible();
  expect(
    group('CSV Exports')
      .getAllByRole('link')
      .map((link) => link.textContent)
  ).toEqual(['Export selected CSV', 'Export selected Distributions CSV']);
  expect(
    group('Selection').getByText('Save and review selection')
  ).toBeVisible();
  expect(screen.queryByText('Delete selected')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Clear selection' }));
  expect(primary).not.toBeChecked();
  expect(menu()).toBeNull();
  expect(posts).toHaveLength(0);
  fireEvent.click(history);
  expect(
    await screen.findByRole('heading', { name: 'Bulk edit history' })
  ).toBeVisible();
});

it.each([false, true])(
  'exports the full saved selection across pages (page checked first: %s)',
  async (selectPage) => {
    const filters = { source: ['maps'] };
    const { posts } = setup(
      '/resources?' + new URLSearchParams({ filters: JSON.stringify(filters) })
    );
    const page = await screen.findByRole('checkbox', {
      name: 'Select all Resources on this page',
    });
    if (selectPage) fireEvent.click(page);
    const all = screen.getByRole('button', { name: 'Select all 30 matches' });
    expect(
      all.compareDocumentPosition(page) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
    fireEvent.click(all);
    // A pending select-all must not offer the old page-only download.
    expect(screen.queryByRole('button', { name: 'Actions' })).toBeNull();
    await screen.findByText('All 30 selected');
    fireEvent.click(screen.getByRole('button', { name: 'Actions' }));
    expect(
      screen.getByRole('link', { name: 'Export selected CSV' })
    ).toHaveAttribute(
      'href',
      '/api/v1/admin/resources/csv/export?format=labels&selection_id=saved'
    );
    expect(
      screen.getByRole('link', { name: 'Export selected Distributions CSV' })
    ).toHaveAttribute(
      'href',
      '/api/v1/admin/resources/csv/distributions/export?selection_id=saved'
    );
    expect(posts).toHaveLength(1);
    expect(posts[0].body).toEqual({ q: '', set_id: null, filters });
  }
);

it('discards a delayed select-all response after the user changes the checked rows', async () => {
  const { fetch } = setup('/resources');
  const all = await screen.findByRole('button', {
    name: 'Select all 30 matches',
  });
  let resolve!: (response: ReturnType<typeof ok>) => void;
  const pending = new Promise<ReturnType<typeof ok>>((done) => {
    resolve = done;
  });
  fetch.mockReturnValueOnce(pending);
  fireEvent.click(all);
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select map/2' }));
  resolve(ok({ selection_id: 'late', total: 30 }));
  await pending;
  fireEvent.click(screen.getByRole('button', { name: 'Actions' }));
  expect(
    await screen.findByRole('link', { name: 'Export selected CSV' })
  ).toHaveAttribute(
    'href',
    '/api/v1/admin/resources/csv/export?format=labels&ids=map%2F2'
  );
  expect(screen.getByText('1 selected')).toBeVisible();
});

it('previews distinct operations on multiple list fields and ignores cleared inputs', async () => {
  const { posts } = setup('/resources/selections/saved/bulk-edit');
  const fields = await screen.findByLabelText('Add a field');
  const add = (value: string) =>
    fireEvent.change(fields, { target: { value } });
  const choose = (label: string, value: string) =>
    fireEvent.change(screen.getByLabelText('Action for ' + label), {
      target: { value },
    });
  const preview = screen.getByRole('button', { name: 'Preview changes' });
  add('dct_publisher_sm');
  choose('publisher', 'append');
  fireEvent.click(screen.getByRole('button', { name: 'Add publisher' }));
  expect(preview).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Publisher 1'), {
    target: { value: 'Museum' },
  });
  add('gbl_indexYear_im');
  choose('index year', 'remove');
  fireEvent.click(
    screen.getByRole('button', { name: 'Enter a value to remove' })
  );
  fireEvent.change(screen.getByLabelText('Index Year 1'), {
    target: { value: '1999' },
  });
  add('dct_subject_sm');
  choose('subject', 'clear');
  expect(screen.queryByRole('button', { name: 'Add subject' })).toBeNull();
  add('dct_format_s');
  expect(screen.queryByLabelText('Action for format')).toBeNull();
  fireEvent.change(screen.getByLabelText('New format'), {
    target: { value: 'CSV' },
  });
  fireEvent.click(preview);
  await screen.findByRole('alert');
  expect(posts[0].body).toEqual({
    selection_id: 'saved',
    values: { dct_format_s: 'CSV' },
    append_values: { dct_publisher_sm: ['Museum'] },
    remove_values: { gbl_indexYear_im: [1999] },
    clear_fields: ['dct_subject_sm'],
  });
});

it('explains each skipped Resource and totals the reasons across pages', async () => {
  const retired =
    'This Resource is retired. Restore it to Draft, then select it again.';
  const conflict = 'This Resource or its Set changed after it was selected.';
  const row = (id: string, status: string, reason: string | null) => ({
    resource_id: id,
    publication_state: 'draft',
    before_version: 1,
    after_version: null,
    status,
    reason,
    changes: {},
  });
  setup('/resource-bulk-actions/skips', true, {
    skips: {
      id: 'skips',
      selection_id: 'saved',
      reverts: null,
      actor_name: 'Staff member',
      created_at: '2026-11-19T14:00:00Z',
      applied_at: null,
      applied_by: null,
      field_labels: {},
      items: [
        row('map/1', 'ready', null),
        row('map/2', 'read_only', retired),
        row('map/3', 'conflict', conflict),
      ],
      totals: { ready: 1, read_only: 40, conflict: 1 },
      skip_reasons: { [retired]: 40, [conflict]: 1 },
      total: 42,
      offset: 0,
      limit: 25,
    },
  });
  const skipped = await screen.findByRole('region', {
    name: 'Skipped Resources',
  });
  expect(skipped).toHaveTextContent('40 · ' + retired);
  expect(skipped).toHaveTextContent('1 · ' + conflict);
  expect(screen.getByRole('row', { name: /map\/2/ })).toHaveTextContent(
    retired
  );
  expect(screen.getByRole('row', { name: /map\/3/ })).toHaveTextContent(
    conflict
  );
  expect(screen.getByRole('row', { name: /map\/1/ })).not.toHaveTextContent(
    'This Resource'
  );
});
