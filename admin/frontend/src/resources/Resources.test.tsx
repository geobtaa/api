import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import {
  MemoryRouter,
  createMemoryRouter,
  RouterProvider,
  Routes,
  Route,
} from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import editorContract from './editor.contract.fixture.json';
import { ResourceDetail, ResourceList } from './ResourcePages';

vi.mock('ogm-viewer', () => ({}));
// The editor test checks unsaved state, independent of the map library's load time.
vi.mock('./viewerRecord', () => ({
  preparePreview: () => ({ choices: [], record: () => ({}) }),
}));
customElements.define(
  'ogm-viewer',
  class extends HTMLElement {
    async loadRecord() {}
  }
);

const resource = {
  id: 'map/1',
  set_id: 'source-1',
  set_title: 'Demo collection',
  publication_state: 'draft',
  lock_version: 1,
  metadata: {
    id: 'map/1',
    dct_title_s: 'Historic map',
    gbl_resourceClass_sm: ['Maps'],
  },
};
const managingSet = {
  set_id: 'source-1',
  title: 'Demo collection',
  legacy_code: 'demo-collection',
};
const record = { id: 'map/1', dct_title_s: 'Historic map' };
function ok(data: unknown) {
  return { ok: true, json: async () => data };
}
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

it('searches and pages through saved Resources', async () => {
  const fetch = vi.fn(async (url: string) =>
    ok(
      url.includes('offset=25')
        ? { items: [], total: 26, limit: 25 }
        : { items: [resource], total: 26, limit: 25, can_validate: true }
    )
  );
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter>
      <ResourceList />
    </MemoryRouter>
  );
  expect(
    await screen.findByRole('link', { name: 'Historic map' })
  ).toHaveAttribute('href', '/resources/~bWFwLzE');
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select map/1' }));
  fireEvent.click(screen.getByRole('button', bulkActions));
  expect(
    screen.getByRole('link', { name: 'Export selected CSV' })
  ).toBeInTheDocument();
  expect(
    screen.queryByRole('button', { name: 'Validate selected drafts' })
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole('link', { name: 'Unassigned drafts' })
  ).not.toBeInTheDocument();
  fireEvent.click(
    within(
      screen.getByRole('navigation', { name: 'Resource pagination top' })
    ).getByRole('button', { name: 'Next' })
  );
  expect(await screen.findByText(/No Resources match/)).toBeInTheDocument();
  fireEvent.click(
    within(
      screen.getByRole('navigation', { name: 'Resource pagination bottom' })
    ).getByRole('button', { name: 'Previous' })
  );
  await screen.findByRole('link', { name: 'Historic map' });
  fireEvent.change(screen.getByLabelText('Search keywords or Resource ID'), {
    target: { value: 'Historic' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Search' }));
  await waitFor(() =>
    expect(fetch).toHaveBeenLastCalledWith(
      expect.stringContaining('q=Historic'),
      expect.anything()
    )
  );
});
it('recovers from a Resource list dependency failure', async () => {
  let fail = true;
  const fetch = vi.fn(async (url: string) => {
    if (url.endsWith('/facets')) return ok([]);
    if (fail) {
      fail = false;
      throw new Error('offline');
    }
    return ok({ items: [], total: 0, offset: 0, limit: 25 });
  });
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter>
      <ResourceList />
    </MemoryRouter>
  );
  await screen.findByRole('alert');
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('0 Resources')).toBeInTheDocument();
});
it('opens standalone metadata and offers first assignment to authorized staff', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      if (url.includes('/relationships?') || url.includes('/admin/assets?'))
        return ok({ items: [], total: 0, offset: 0, limit: 25 });
      if (url.includes('/contracts/resources'))
        return ok({ ...editorContract, can_update: false });
      return ok({
        ...resource,
        set_id: null,
        set_title: null,
        source_id: null,
        can_associate: true,
        source_record: record,
        import_warnings: ['Incomplete source'],
      });
    })
  );
  render(
    <RouterProvider
      router={createMemoryRouter(
        [{ path: '/resources/:resourceId', element: <ResourceDetail /> }],
        { initialEntries: ['/resources/~bWFwLzE'] }
      )}
    />
  );
  expect(
    await screen.findByRole('heading', { name: 'Historic map' })
  ).toBeInTheDocument();
  expect(
    screen.queryByRole('link', { name: 'Change managing Set' })
  ).not.toBeInTheDocument();
  expect(await screen.findByText('None (standalone)')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Assign Set' })).toBeEnabled();
  expect(
    screen.queryByRole('button', { name: 'Remove from Set' })
  ).not.toBeInTheDocument();
  expect(fetch).toHaveBeenCalledWith(
    '/api/v1/admin/resources/~bWFwLzE',
    expect.anything()
  );
  const relationshipsTab = await screen.findByRole('tab', {
    name: 'Relationships',
  });
  expect(
    screen.queryByRole('region', { name: 'Relationships' })
  ).not.toBeInTheDocument();
  fireEvent.click(relationshipsTab);
  const metadataPanel = screen.getByRole('tabpanel', {
    name: 'Relationships',
  });
  expect(
    await within(metadataPanel).findByText('No saved relationships.')
  ).toBeVisible();
  fireEvent.click(screen.getByText('Import evidence and warnings'));
  expect(screen.getByText('Incomplete source')).toBeVisible();
});
it('keeps unsaved edits and the active metadata tab when inspecting the saved Resource', async () => {
  const fetch = vi.fn(async (url: string) => {
    if (url.includes('/metadata?'))
      return ok({ ...record, gbl_mdVersion_s: 'Aardvark' });
    if (url.includes('/admin/assets?')) return ok({ items: [], total: 0 });
    if (url.includes('/contracts/resources'))
      return ok({ ...editorContract, can_update: true });
    return ok({ ...resource, editable: true });
  });
  vi.stubGlobal('fetch', fetch);
  render(
    <RouterProvider
      router={createMemoryRouter(
        [{ path: '/resources/:resourceId', element: <ResourceDetail /> }],
        { initialEntries: ['/resources/~bWFwLzE'] }
      )}
    />
  );
  fireEvent.change(await screen.findByDisplayValue('Historic map'), {
    target: { value: 'Unsaved title' },
  });
  const credits = screen.getByRole('tab', { name: 'Credits' });
  fireEvent.click(credits);
  fetch.mockClear();
  fireEvent.click(screen.getByRole('button', { name: 'OGM Viewer' }));
  expect(
    await screen.findByLabelText('Saved Resource OGM viewer')
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(credits).toHaveAttribute('aria-selected', 'true');
  fireEvent.click(screen.getByRole('tab', { name: 'Description' }));
  expect(screen.getByDisplayValue('Unsaved title')).toBeVisible();
  expect(screen.getByText('Unsaved changes')).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0][0]).toContain('/metadata?version=1');
});

it('reports a missing or inaccessible Resource', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404 }));
  render(
    <MemoryRouter initialEntries={['/resources/missing']}>
      <Routes>
        <Route path="/resources/:resourceId" element={<ResourceDetail />} />
      </Routes>
    </MemoryRouter>
  );
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Resource unavailable'
  );
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
});

it('retains Set scope through search, paging, detail links, and explicit clearing', async () => {
  const fetch = vi.fn(async (url: string) =>
    url.includes('/sets/')
      ? ok(managingSet)
      : ok({ items: [resource], total: 26, limit: 25 })
  );
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter initialEntries={['/resources?set_id=source-1']}>
      <ResourceList />
    </MemoryRouter>
  );
  await screen.findByRole('link', { name: 'Historic map' });
  expect(
    screen.queryByRole('link', { name: 'Import JSON' })
  ).not.toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Import CSV' })).toHaveAttribute(
    'href',
    '/resources/csv?set_id=source-1'
  );
  expect(screen.getByRole('link', { name: 'Historic map' })).toHaveAttribute(
    'href',
    '/resources/~bWFwLzE?set_id=source-1'
  );
  await waitFor(() =>
    expect(fetch).toHaveBeenCalledWith(
      expect.stringContaining('set_id=source-1'),
      expect.anything()
    )
  );
  fireEvent.change(screen.getByLabelText('Search keywords or Resource ID'), {
    target: { value: 'Historic' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Search' }));
  await screen.findByRole('link', { name: 'Historic map' });
  fireEvent.click(
    within(
      screen.getByRole('navigation', { name: 'Resource pagination top' })
    ).getByRole('button', { name: 'Next' })
  );
  await waitFor(() =>
    expect(fetch).toHaveBeenLastCalledWith(
      expect.stringContaining('q=Historic&offset=25&set_id=source-1'),
      expect.anything()
    )
  );
  expect(
    await screen.findByRole('link', { name: 'Historic map' })
  ).toHaveAttribute(
    'href',
    '/resources/~bWFwLzE?set_id=source-1&q=Historic&offset=25'
  );
  fireEvent.click(screen.getByRole('button', { name: 'Clear Set filter' }));
  await waitFor(() =>
    expect(fetch).toHaveBeenLastCalledWith(
      '/api/v1/admin/resources?q=Historic&offset=0',
      expect.anything()
    )
  );
  expect(
    screen.queryByRole('button', { name: 'Clear Set filter' })
  ).not.toBeInTheDocument();
});
it.each([
  ['draft', '/', 'https://portal.example.org/', 'https://portal.example.org'],
  ['published', '/admin/', '', ''],
  ['unpublished', '/', '', 'https://geo.btaa.org'],
])(
  'links directly to the Geoportal for a %s Resource without edit permissions',
  async (publication_state, adminBase, portalBase, expectedBase) => {
    vi.stubEnv('BASE_URL', adminBase);
    vi.stubEnv('VITE_GEOPORTAL_BASE_URL', portalBase);
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url.includes('/admin/assets?')) return ok({ items: [], total: 0 });
        if (url.includes('/contracts/resources'))
          return ok({ ...editorContract, can_update: false });
        return ok({ ...resource, publication_state, editable: false });
      })
    );
    render(
      <MemoryRouter initialEntries={['/resources/~bWFwLzE']}>
        <Routes>
          <Route path="/resources/:resourceId" element={<ResourceDetail />} />
        </Routes>
      </MemoryRouter>
    );
    const link = await screen.findByRole('link', { name: /View in Geoportal/ });
    expect(link).toHaveAttribute('href', `${expectedBase}/resources/map%2F1`);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  }
);

it('returns from detail to the same filtered Resource page', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      if (url.includes('/admin/assets?'))
        return ok({ items: [], total: 0, offset: 0, limit: 5 });
      if (url.endsWith('/contracts/resources')) return ok(editorContract);
      return ok({ ...resource, source_record: record, import_warnings: [] });
    })
  );
  render(
    <RouterProvider
      router={createMemoryRouter(
        [{ path: '/resources/:resourceId', element: <ResourceDetail /> }],
        {
          initialEntries: [
            '/resources/~bWFwLzE?set_id=source-1&q=Historic&offset=25',
          ],
        }
      )}
    />
  );
  await screen.findByRole('heading', { name: 'Historic map' });
  await screen.findByRole('tab', { name: 'Description' });
  await screen.findByText('0 attached files');
  expect(screen.getByRole('link', { name: '← Resources' })).toHaveAttribute(
    'href',
    '/resources?set_id=source-1&q=Historic&offset=25'
  );
});
it('keeps the filter visible if its Set label cannot load', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      if (url.includes('/sets/')) throw new Error('denied');
      return ok({ items: [], total: 0, limit: 25 });
    })
  );
  render(
    <MemoryRouter initialEntries={['/resources?set_id=source-1']}>
      <ResourceList />
    </MemoryRouter>
  );
  await screen.findByText('0 Resources');
  expect(screen.getByRole('link', { name: 'source-1' })).toBeInTheDocument();
});

const bulkActions = { name: 'Actions' };
function chooseAction(name: string) {
  fireEvent.click(screen.getByRole('button', bulkActions));
  fireEvent.click(screen.getByRole('button', { name }));
}

const draft = {
  ...resource,
  publication_targets: ['published', 'unpublished'],
};
const live = {
  ...resource,
  lock_version: 2,
  publication_state: 'published',
  publication_targets: ['draft', 'unpublished'],
};

it('shows colored badges and applies an Actions command to only the checked row without bulk permission', async () => {
  let item = draft;
  const other = {
    ...resource,
    id: 'map/2',
    metadata: { dct_title_s: 'Protected map' },
    publication_state: 'unpublished',
    publication_targets: [],
    publication_blocker: 'Published-edit permission required',
  };
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    if (url.endsWith('/facets')) return ok([]);
    if (options?.method === 'PUT') {
      item = live;
      return ok(item);
    }
    return ok({
      items: [item, other],
      total: 27,
      offset: 25,
      limit: 25,
      can_select: true,
      can_publish: false,
    });
  });
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter initialEntries={['/resources?q=map&offset=25']}>
      <ResourceList />
    </MemoryRouter>
  );
  expect(await screen.findByText('Draft')).toHaveClass(
    'ml-auto',
    'bg-text-secondary/10',
    'text-text-secondary'
  );
  expect(
    screen.getByTitle('Published-edit permission required')
  ).toHaveTextContent('Unpublished');
  expect(screen.getByText('Unpublished')).toHaveClass(
    'ml-auto',
    'bg-danger-soft',
    'text-danger'
  );
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', bulkActions)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select map/2' }));
  fireEvent.click(screen.getByRole('button', bulkActions));
  expect(
    screen.queryByRole('button', { name: 'Publish' })
  ).not.toBeInTheDocument();
  expect(screen.getByText('Published-edit permission required')).toBeVisible();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select map/2' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select map/1' }));
  const menu = screen.getByRole('button', bulkActions);
  fireEvent.click(menu);
  const commands = within(
    screen.getByRole('group', { name: 'Publication State' })
  );
  expect(commands.getAllByRole('button').map((b) => b.textContent)).toEqual([
    'Publish',
    'Unpublish',
    'Set as Draft',
  ]);
  expect(commands.getByRole('button', { name: 'Set as Draft' })).toBeDisabled();
  fireEvent.keyDown(menu, { key: 'Escape' });
  expect(
    screen.queryByRole('group', { name: 'Publication State' })
  ).not.toBeInTheDocument();
  chooseAction('Publish');
  expect(await screen.findByText('Published')).toHaveClass(
    'ml-auto',
    'bg-success-soft',
    'text-success'
  );
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(
    screen.getByRole('checkbox', { name: 'Select map/1' })
  ).not.toBeChecked();
  expect(screen.queryByRole('button', bulkActions)).not.toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Historic map' })).toHaveAttribute(
    'href',
    '/resources/~bWFwLzE?q=map&offset=25'
  );
  const writes = fetch.mock.calls.filter(([, opts]) => opts?.method === 'PUT');
  expect(writes).toHaveLength(1);
  expect(writes[0][0]).toBe('/api/v1/admin/resources/~bWFwLzE/publication');
  expect(JSON.parse(String(writes[0][1]?.body))).toEqual({
    lock_version: 1,
    target: 'published',
  });
  expect(writes[0][1]?.headers).toMatchObject({
    'X-GEOMG-Request': '1',
    'Idempotency-Key': expect.any(String),
  });
  expect(
    fetch.mock.calls.filter(([url]) => url.includes('q=map&offset=25'))
  ).toHaveLength(2);
});

it('refreshes filtered results after changing publication and drops rows that no longer match', async () => {
  let rows = [live];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, options?: RequestInit) => {
      if (url.endsWith('/facets')) return ok([]);
      if (options?.method === 'PUT') {
        rows = [];
        return ok({ ...draft, lock_version: 3 });
      }
      return ok({
        can_select: true,
        items: rows,
        total: rows.length,
        offset: 0,
        limit: 25,
      });
    })
  );
  render(
    <MemoryRouter
      initialEntries={[
        '/resources?filters=' +
          encodeURIComponent('{"publication":["published"]}'),
      ]}
    >
      <ResourceList />
    </MemoryRouter>
  );
  fireEvent.click(
    await screen.findByRole('checkbox', { name: 'Select map/1' })
  );
  chooseAction('Set as Draft');
  expect(await screen.findByText(/No Resources match/)).toBeVisible();
  expect(screen.getByText('0 Resources')).toBeVisible();
});

it('keeps the saved state on a failed row update and reloads a stale version', async () => {
  let item = draft;
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    if (url.endsWith('/facets')) return ok([]);
    if (options?.method === 'PUT') {
      item = live;
      return new Response(
        JSON.stringify({
          detail: { code: 'stale_version', message: 'Resource changed' },
        }),
        { status: 409 }
      );
    }
    return ok({
      can_select: true,
      items: [item],
      total: 1,
      offset: 0,
      limit: 25,
    });
  });
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter>
      <ResourceList />
    </MemoryRouter>
  );
  fireEvent.click(
    await screen.findByRole('checkbox', { name: 'Select map/1' })
  );
  fetch.mockRejectedValueOnce(new Error('offline'));
  chooseAction('Unpublish');
  expect(await screen.findByRole('alert')).toHaveTextContent('retry');
  expect(screen.getByText('Draft')).toBeVisible();
  chooseAction('Unpublish');
  const refresh = await screen.findByRole('button', {
    name: 'Refresh results',
  });
  expect(screen.getByRole('button', bulkActions)).toBeDisabled();
  const writes = fetch.mock.calls.filter(([, opts]) => opts?.method === 'PUT');
  expect(writes[0][1]?.headers).toEqual(writes[1][1]?.headers);
  fireEvent.click(refresh);
  expect(await screen.findByText('Published')).toBeVisible();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it('keeps the deletion review separate and returns focus to Actions on cancel', async () => {
  const fetch = vi.fn(async (url: string) => {
    if (url.endsWith('/facets')) return ok([]);
    if (url.endsWith('/preview'))
      return ok({
        counts: { sources: 0, sets: 0, resources: 1 },
        can_cascade: false,
        sets_with_open_tasks: [],
        preview_hash: 'review',
      });
    return ok({
      items: [draft],
      total: 1,
      limit: 25,
      can_select: true,
      can_delete: true,
    });
  });
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter>
      <ResourceList />
    </MemoryRouter>
  );
  fireEvent.click(
    await screen.findByRole('checkbox', { name: 'Select map/1' })
  );
  fireEvent.click(screen.getByRole('button', bulkActions));
  const selection = within(screen.getByRole('group', { name: 'Selection' }));
  expect(selection.getByText('Save and review selection')).toBeVisible();
  fireEvent.click(selection.getByRole('button', { name: 'Delete selected' }));
  expect(await screen.findByRole('dialog')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(screen.getByRole('button', bulkActions)).toHaveFocus();
  expect(screen.getByRole('checkbox', { name: 'Select map/1' })).toBeChecked();
  expect(
    fetch.mock.calls
      .filter(([url]) => url.includes('catalog-deletions'))
      .map(([url]) => url)
  ).toEqual(['/api/v1/admin/catalog-deletions/preview']);
});
