import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { createMemoryRouter, Link, RouterProvider } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import { ResourceEditor, type ResourceDetailData } from './ResourceEditor';
import contract from './editor.contract.fixture.json';

const initial: ResourceDetailData = {
  id: 'map/1',
  source_id: 'parent',
  set_id: 'source',
  set_title: 'Example collection',
  publication_state: 'draft',
  lock_version: 1,
  editable: true,
  metadata: {
    id: 'map/1',
    dct_title_s: 'Original title',
    dct_description_sm: ['Description'],
    schema_provider_s: 'Original provider',
    gbl_resourceClass_sm: ['Maps'],
    gbl_mdVersion_s: 'Aardvark',
    gbl_georeferenced_b: false,
    gbl_indexYear_im: [1900],
  },
  distributions: [
    { distribution_type_id: 7, url: 'https://example.org', label: null },
  ],
  source_record: { id: 'map/1' },
  import_warnings: [],
};
const ok = (data: unknown) => ({ ok: true, json: async () => data });
function setup({
  editable = true,
  published = false,
  canPublish = false,
  projectionStatus = 'pending',
} = {}) {
  let current: ResourceDetailData = {
    ...initial,
    editable,
    publication_blocker: canPublish
      ? null
      : 'You need published-edit permission to change publication.',
    publication_targets: canPublish
      ? published
        ? ['draft', 'unpublished']
        : ['published', 'unpublished']
      : [],
    publication_state: published ? 'published' : 'draft',
  };
  const saved = vi.fn();
  const patches: RequestInit[] = [];
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    if (url.includes('/relationships?')) {
      const offset = Number(
        new URL(url, 'http://localhost').searchParams.get('offset')
      );
      return ok({
        items: [
          {
            relationship: offset ? 'Has part' : 'Is part of',
            id: offset ? 'child' : 'parent',
            title: `${offset ? 'Child' : 'Parent'} map v${current.lock_version}`,
            set_id: 'source',
          },
        ],
        total: 2,
        offset,
        limit: 1,
      });
    }
    if (url.endsWith('/publication')) {
      const { target } = JSON.parse(String(options?.body));
      current = {
        ...current,
        lock_version: current.lock_version + 1,
        publication_state: target,
        publication_targets:
          target === 'published'
            ? ['draft', 'unpublished']
            : target === 'draft'
              ? ['published', 'unpublished']
              : ['draft', 'published'],
        projection_status: target === 'published' ? 'pending' : 'unlisted',
      };
      return ok(current);
    }
    if (url.endsWith('/published-edits/preview'))
      return ok({
        preview_id: 'reviewed',
        changes: {
          dct_title_s: { before: 'Original title', after: 'Alpha title' },
        },
      });
    if (url.endsWith('/published-edits'))
      return ok({
        ...current,
        lock_version: 2,
        projection_status: projectionStatus,
      });
    if (options?.method === 'PATCH') {
      patches.push(options);
      const payload = JSON.parse(String(options.body));
      const metadata = { ...current.metadata, ...payload.values };
      for (const name of payload.clear_fields) delete metadata[name];
      current = {
        ...current,
        lock_version: current.lock_version + 1,
        metadata,
        distributions: payload.distributions ?? current.distributions,
      };
      return ok(current);
    }
    return ok(url.endsWith('/contracts/resources') ? contract : current);
  });
  vi.stubGlobal('fetch', fetch);
  const router = createMemoryRouter([
    {
      path: '/',
      element: (
        <>
          <Link to="/elsewhere">Leave editor</Link>
          <ResourceEditor item={current} onSaved={saved} />
        </>
      ),
    },
    { path: '/elsewhere', element: <h1>Elsewhere</h1> },
  ]);
  render(<RouterProvider router={router} />);
  return { fetch, saved, patches, router };
}
afterEach(() => vi.unstubAllGlobals());
async function ready() {
  await screen.findByRole('tab', { name: 'Description' });
}
const tab = (name: string) =>
  fireEvent.click(screen.getByRole('tab', { name }));
it('groups saved relationships with metadata and refreshes them after saving', async () => {
  const { patches } = setup();
  await ready();
  expect(
    screen.queryByRole('region', { name: 'Relationships' })
  ).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Title'), {
    target: { value: 'Edited title' },
  });
  tab('Relationships');
  const panel = screen.getByRole('tabpanel', {
    name: 'Relationships',
  });
  expect(
    screen.queryByRole('tab', { name: 'Rights & relationships' })
  ).not.toBeInTheDocument();
  expect(
    within(panel).queryByLabelText('Access Rights')
  ).not.toBeInTheDocument();
  fireEvent.click(within(panel).getByRole('button', { name: 'Relation' }));
  fireEvent.change(within(panel).getByLabelText('Relation 1'), {
    target: { value: 'related-map' },
  });
  expect(
    await within(panel).findByRole('link', { name: 'Parent map v1' })
  ).toBeVisible();
  fireEvent.click(
    within(panel).getByRole('button', { name: 'Next relationships' })
  );
  expect(
    await within(panel).findByRole('link', { name: 'Child map v1' })
  ).toBeVisible();
  expect(patches).toHaveLength(0);
  expect(screen.getByText('Unsaved changes')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  expect(
    await within(panel).findByRole('link', { name: 'Parent map v2' })
  ).toBeVisible();
  expect(patches).toHaveLength(1);
  expect(JSON.parse(String(patches[0].body)).values.dct_relation_sm).toEqual([
    'related-map',
  ]);
  tab('Rights');
  expect(
    screen.queryByRole('region', { name: 'Relationships' })
  ).not.toBeInTheDocument();
  tab('Access');
  expect(screen.getByLabelText('Access Rights')).toBeVisible();
});

it('keeps saved relationship navigation usable with read-only metadata', async () => {
  setup({ editable: false });
  await ready();
  tab('Relationships');
  expect(
    await screen.findByRole('link', { name: 'Parent map v1' })
  ).toBeVisible();
  const next = screen.getByRole('button', { name: 'Next relationships' });
  expect(next).toBeEnabled();
  fireEvent.click(next);
  expect(
    await screen.findByRole('link', { name: 'Child map v1' })
  ).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Save changes' })
  ).not.toBeInTheDocument();
});

it('uses a compact section layout and saves only changed fields', async () => {
  const { patches, saved } = setup();
  await ready();
  expect(screen.getByLabelText('Title')).toHaveValue('Original title');
  expect(
    screen.queryByLabelText('Institutional Holdings')
  ).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Title'), {
    target: { value: 'Edited title' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  expect(await screen.findByText('Changes saved.')).toBeInTheDocument();
  expect(JSON.parse(String(patches[0].body))).toEqual({
    values: { dct_title_s: 'Edited title' },
    clear_fields: [],
  });
  expect(saved).toHaveBeenCalled();
});
it('keeps an initially empty date unchanged after typing and erasing it', async () => {
  const { patches } = setup();
  await ready();
  tab('Lifecycle');
  const date = screen.getByLabelText('Date Retired');
  fireEvent.change(date, { target: { value: '2026-01-01' } });
  fireEvent.change(date, { target: { value: '' } });
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
  expect(patches).toHaveLength(0);
});
it('edits repeatable values and explicit clears across sections', async () => {
  const { patches } = setup();
  await ready();
  fireEvent.click(screen.getByRole('button', { name: 'Add description' }));
  fireEvent.change(screen.getByLabelText('Description 2'), {
    target: { value: 'Second description' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Remove Description 1' }));
  tab('Credits');
  fireEvent.click(
    screen.getByRole('button', { name: 'Clear Institutional Holdings' })
  );
  expect(screen.getByText('This field will be cleared.')).toBeInTheDocument();
  fireEvent.click(
    screen.getByRole('button', {
      name: 'Undo clear for Institutional Holdings',
    })
  );
  expect(screen.getByLabelText('Institutional Holdings')).toHaveValue(
    'Original provider'
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Clear Institutional Holdings' })
  );
  tab('Temporal');
  fireEvent.change(screen.getByLabelText('Index Year 1'), {
    target: { value: '0' },
  });
  tab('Spatial');
  fireEvent.change(screen.getByLabelText('Georeferenced'), {
    target: { value: 'true' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByText('Changes saved.');
  expect(JSON.parse(String(patches[0].body))).toMatchObject({
    values: {
      dct_description_sm: ['Second description'],
      gbl_indexYear_im: [0],
      gbl_georeferenced_b: true,
    },
    clear_fields: ['schema_provider_s'],
  });
});
it('adds, labels, reorders, and removes structured Distributions', async () => {
  const { patches } = setup();
  await ready();
  tab('Distributions');
  expect(
    screen.getByRole('link', { name: 'Export saved Distributions CSV' })
  ).toHaveAttribute(
    'href',
    '/api/v1/admin/resources/csv/distributions/export?ids=map%2F1'
  );
  fireEvent.click(screen.getByRole('button', { name: 'Add Distribution' }));
  fireEvent.change(screen.getByLabelText('Type 2'), { target: { value: '8' } });
  fireEvent.change(screen.getByLabelText('URL 2'), {
    target: { value: 'https://example.org/download' },
  });
  fireEvent.change(screen.getByLabelText('Label 2'), {
    target: { value: 'Data' },
  });
  fireEvent.click(
    screen.getByRole('button', { name: 'Move Distribution 2 up' })
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Remove Distribution 2' })
  );
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByText('Changes saved.');
  expect(JSON.parse(String(patches[0].body)).distributions).toEqual([
    {
      distribution_type_id: 8,
      url: 'https://example.org/download',
      label: 'Data',
    },
  ]);
});
it('keeps the section selector and vertical tabs in sync without saving', async () => {
  const { patches } = setup();
  await ready();
  expect(
    screen.getByRole('tablist', { name: 'Resource metadata sections' })
  ).toHaveAttribute('aria-orientation', 'vertical');
  const selector = screen.getByRole('combobox', { name: 'Section' });
  fireEvent.change(screen.getByLabelText('Title'), {
    target: { value: 'My draft' },
  });
  fireEvent.change(selector, { target: { value: 'Credits' } });
  expect(screen.getByRole('tab', { name: 'Credits' })).toHaveAttribute(
    'aria-selected',
    'true'
  );
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Credits' }), {
    key: 'ArrowUp',
  });
  expect(screen.getByRole('tab', { name: 'Description' })).toHaveFocus();
  expect(selector).toHaveValue('Description');
  expect(screen.getByLabelText('Title')).toHaveValue('My draft');
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Description' }), {
    key: 'ArrowDown',
  });
  expect(screen.getByRole('tab', { name: 'Credits' })).toHaveFocus();
  tab('Description');
  expect(patches).toHaveLength(0);
});
it('supports keyboard tab navigation and read-only metadata', async () => {
  setup({ editable: false });
  await ready();
  const first = screen.getByRole('tab', { name: 'Description' });
  fireEvent.keyDown(first, { key: 'ArrowRight' });
  expect(screen.getByRole('tab', { name: 'Credits' })).toHaveAttribute(
    'aria-selected',
    'true'
  );
  expect(screen.getByLabelText('Institutional Holdings')).toBeDisabled();
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Credits' }), {
    key: 'End',
  });
  expect(screen.getByRole('tab', { name: 'Distributions' })).toHaveAttribute(
    'aria-selected',
    'true'
  );
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Distributions' }), {
    key: 'Home',
  });
  fireEvent.keyDown(first, { key: 'ArrowLeft' });
  expect(screen.getByRole('tab', { name: 'Distributions' })).toHaveFocus();
  expect(
    screen.queryByRole('button', { name: 'Save changes' })
  ).not.toBeInTheDocument();
});
it('retains a draft on save failure and reuses its idempotency key', async () => {
  const { fetch } = setup();
  await ready();
  fireEvent.change(screen.getByLabelText('Title'), {
    target: { value: 'Draft' },
  });
  fetch.mockRejectedValueOnce(new Error('offline'));
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  expect(await screen.findByRole('alert')).toBeInTheDocument();
  expect(screen.getByLabelText('Title')).toHaveValue('Draft');
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByText('Changes saved.');
  const calls = fetch.mock.calls.filter(
    ([, options]) => options?.method === 'PATCH'
  );
  expect(calls[0][1]?.headers).toEqual(calls[1][1]?.headers);
});
it('compares a stale edit with the latest saved record before retrying', async () => {
  const { fetch, patches } = setup();
  await ready();
  fireEvent.change(screen.getByLabelText('Title'), {
    target: { value: 'My draft' },
  });
  fetch.mockResolvedValueOnce({
    ok: false,
    status: 409,
    json: async () => ({
      detail: { code: 'stale_version', message: 'Resource changed' },
    }),
  } as never);
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByRole('alert');
  fetch.mockResolvedValueOnce(
    ok({
      ...initial,
      lock_version: 2,
      metadata: { ...initial.metadata, dct_title_s: 'Another editor' },
    })
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Load latest for comparison' })
  );
  await screen.findByRole('heading', { name: 'Review latest saved changes' });
  expect(screen.getByLabelText('Title')).toHaveValue('My draft');
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
  fireEvent.click(
    screen.getByRole('button', { name: 'Keep my changes on latest version' })
  );
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByText('Changes saved.');
  expect(JSON.parse(String(patches[0].body))).not.toHaveProperty(
    'lock_version'
  );
});
it('can discard a conflicting local draft in favor of the latest record', async () => {
  const { fetch } = setup();
  await ready();
  fireEvent.change(screen.getByLabelText('Title'), {
    target: { value: 'Local' },
  });
  fetch.mockResolvedValueOnce({
    ok: false,
    status: 409,
    json: async () => ({
      detail: { code: 'stale_version', message: 'Changed' },
    }),
  } as never);
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByRole('alert');
  fetch.mockResolvedValueOnce(
    ok({
      ...initial,
      lock_version: 2,
      metadata: { ...initial.metadata, dct_title_s: 'Server' },
    })
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Load latest for comparison' })
  );
  await screen.findByRole('heading', { name: 'Review latest saved changes' });
  fireEvent.click(
    screen.getByRole('button', { name: 'Discard my changes and use latest' })
  );
  expect(screen.getByLabelText('Title')).toHaveValue('Server');
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
});
it('protects unsaved changes when leaving the editor', async () => {
  setup();
  await ready();
  fireEvent.change(screen.getByLabelText('Title'), {
    target: { value: 'Draft' },
  });
  fireEvent.click(screen.getByRole('link', { name: 'Leave editor' }));
  await screen.findByRole('dialog');
  fireEvent.click(screen.getByRole('button', { name: 'Keep editing' }));
  expect(screen.getByLabelText('Title')).toHaveValue('Draft');
  fireEvent.click(screen.getByRole('link', { name: 'Leave editor' }));
  await screen.findByRole('dialog');
  fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }));
  expect(
    await screen.findByRole('heading', { name: 'Elsewhere' })
  ).toBeInTheDocument();
});
it('recovers from editor contract failure', async () => {
  const { fetch } = setup(); // Replace the pending first response before a fresh mount below.
  await ready();
  await act(async () => {});
  fetch.mockRejectedValueOnce(new Error('offline'));
  const router = createMemoryRouter([
    { path: '/', element: <ResourceEditor item={initial} onSaved={vi.fn()} /> },
  ]);
  render(<RouterProvider router={router} />);
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'editor could not be loaded'
  );
  fireEvent.click(screen.getByRole('button', { name: 'Retry editor' }));
  await waitFor(() =>
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  );
});
it('returns to the invalid Distribution URL without losing input', async () => {
  const { fetch } = setup();
  await ready();
  tab('Distributions');
  fireEvent.change(screen.getByLabelText('URL 1'), {
    target: { value: 'bad' },
  });
  tab('Description');
  fetch.mockResolvedValueOnce({
    ok: false,
    status: 422,
    json: async () => ({
      detail: [
        { loc: ['body', 'distributions', 0, 'url'], msg: 'Use an HTTP(S) URL' },
      ],
    }),
  } as never);
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'distributions.0.url: Use an HTTP(S) URL'
  );
  await waitFor(() => expect(screen.getByLabelText('URL 1')).toHaveFocus());
  expect(screen.getByLabelText('URL 1')).toHaveValue('bad');
});

it.each([
  ['pending', 'Saved · updating dev2'],
  ['live', 'Live on dev2'],
])(
  'reports the confirmed public revision as %s',
  async (projectionStatus, message) => {
    const { fetch } = setup({ published: true, projectionStatus });
    await ready();
    fireEvent.change(screen.getByLabelText('Title'), {
      target: { value: 'Alpha title' },
    });
    fireEvent.click(
      screen.getByRole('button', { name: 'Preview published changes' })
    );
    expect(
      await screen.findByRole('region', { name: 'Published edit preview' })
    ).toBeVisible();
    fireEvent.click(
      screen.getByRole('button', { name: 'Confirm published changes' })
    );
    expect(await screen.findByText(message)).toBeVisible();
    const submitted = fetch.mock.calls.find(([url]) =>
      url.endsWith('/published-edits')
    );
    expect(JSON.parse(String(submitted?.[1]?.body))).toMatchObject({
      confirmed: true,
      preview_id: 'reviewed',
    });
  }
);

function publicationSelect() {
  return screen.getByRole('combobox', { name: 'Publication state' });
}

function chooseState(value: string) {
  fireEvent.change(publicationSelect(), { target: { value } });
}

it('publishes suppressed Resources with read-only metadata and explains search visibility', async () => {
  const { fetch } = setup({ canPublish: true, editable: false });
  await ready();
  fetch.mockResolvedValueOnce(
    ok({
      ...initial,
      editable: false,
      metadata: { ...initial.metadata, gbl_suppressed_b: true },
      publication_state: 'published',
      publication_targets: ['draft', 'unpublished'],
      projection_status: 'live',
      lock_version: 2,
    })
  );
  chooseState('published');
  expect(
    await screen.findByText(
      /Hidden from Geoportal search. Accessible by direct link/
    )
  ).toBeVisible();
  expect(publicationSelect()).toHaveDisplayValue('Published');
  expect(publicationSelect()).toBeEnabled();
});

it('changes the saved publication state immediately without a dialog', async () => {
  const { fetch, saved } = setup({ canPublish: true });
  await ready();
  expect(publicationSelect()).toHaveDisplayValue('Draft');
  expect(
    within(publicationSelect())
      .getAllByRole('option')
      .map((option) => option.textContent)
  ).toEqual(['Draft', 'Published', 'Unpublished']);
  chooseState('published');
  expect(publicationSelect()).toBeDisabled();
  expect(screen.getByText('Saving publication state…')).toBeVisible();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(await screen.findByText('Resource published.')).toBeVisible();
  expect(screen.getByText('Updating the Geoportal…')).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Preview published changes' })
  ).toBeDisabled();
  expect(publicationSelect()).toHaveDisplayValue('Published');
  chooseState('unpublished');
  expect(
    await screen.findByText('Visible by direct link or import ID')
  ).toBeVisible();
  expect(publicationSelect()).toHaveDisplayValue('Unpublished');
  expect(screen.getByLabelText('Title')).toBeEnabled();
  expect(saved).toHaveBeenLastCalledWith(
    expect.objectContaining({
      publication_state: 'unpublished',
      lock_version: 3,
    })
  );
  chooseState('draft');
  expect(await screen.findByText('Resource moved to draft.')).toBeVisible();
  const changes = fetch.mock.calls.filter(([url]) =>
    url.endsWith('/publication')
  );
  expect(
    changes.map(([, options]) => JSON.parse(String(options?.body)))
  ).toEqual([
    { lock_version: 1, target: 'published' },
    { lock_version: 2, target: 'unpublished' },
    { lock_version: 3, target: 'draft' },
  ]);
  for (const [url, options] of changes) {
    expect(url).toMatch(/resources\/~bWFwLzE\/publication$/);
    expect(options?.method).toBe('PUT');
    expect(options?.headers).toMatchObject({
      'Idempotency-Key': expect.any(String),
      'X-GEOMG-Request': '1',
    });
  }
});

it('keeps unsaved metadata out of publication and recovers from a stale version', async () => {
  const { fetch } = setup({ canPublish: true });
  await ready();
  const select = publicationSelect();
  fireEvent.change(screen.getByLabelText('Title'), {
    target: { value: 'New title' },
  });
  expect(select).toBeDisabled();
  expect(screen.getByText('Save your changes first.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByText('Changes saved.');
  fetch.mockResolvedValueOnce({
    ok: false,
    status: 409,
    json: async () => ({
      detail: { code: 'stale_version', message: 'Resource changed' },
    }),
  } as Response);
  chooseState('published');
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Resource changed'
  );
  expect(select).toBeDisabled();
  fetch.mockResolvedValueOnce(
    ok({
      ...initial,
      lock_version: 3,
      publication_targets: ['draft', 'unpublished'],
      publication_state: 'published',
    })
  );
  fireEvent.click(screen.getByRole('button', { name: 'Load latest version' }));
  await waitFor(() =>
    expect(publicationSelect()).toHaveDisplayValue('Published')
  );
  expect(publicationSelect()).toBeEnabled();
});

it('hides publication actions if the server offers no transition', async () => {
  setup();
  await ready();
  expect(screen.getByText(/need published-edit permission/)).toBeVisible();
  expect(
    screen.queryByRole('combobox', { name: 'Publication state' })
  ).not.toBeInTheDocument();
});

it('retries the same unpublish request and waits for verified unlisted visibility', async () => {
  const { fetch } = setup({ canPublish: true, published: true });
  await ready();
  const withdraw = () => chooseState('unpublished');
  fetch.mockRejectedValueOnce(new Error('offline'));
  withdraw();
  expect(await screen.findByRole('alert')).toHaveTextContent('retry');
  expect(publicationSelect()).toHaveDisplayValue('Published');
  const withdrawn = {
    ...initial,
    publication_state: 'unpublished',
    publication_targets: ['draft', 'published'],
    lock_version: 2,
  };
  fetch.mockResolvedValueOnce(
    ok({ ...withdrawn, projection_status: 'pending' })
  );
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
  try {
    withdraw();
    await screen.findByText('Updating the Geoportal…');
    const calls = fetch.mock.calls.filter(([url]) =>
      url.endsWith('/publication')
    );
    expect(calls[0][1]?.headers).toEqual(calls[1][1]?.headers);
    fetch.mockResolvedValueOnce(
      ok({ ...withdrawn, projection_status: 'unlisted' })
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(
      screen.getByText('Visible by direct link or import ID')
    ).toBeVisible();
    expect(screen.queryByText('Live on the Geoportal')).not.toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

it('stages Access Links separately from Distributions and preserves drafts across all groups (#625)', async () => {
  const { patches } = setup();
  await ready();
  expect(screen.getAllByRole('tab')).toHaveLength(12);
  fireEvent.change(screen.getByLabelText('Title'), {
    target: { value: 'New atlas' },
  });
  tab('Lifecycle');
  expect(screen.getByLabelText('Date Accessioned')).toHaveAttribute(
    'type',
    'date'
  );
  tab('Distributions');
  fireEvent.click(screen.getByRole('button', { name: 'Add Access Link' }));
  fireEvent.change(screen.getByLabelText('Institution code 1'), {
    target: { value: 'umn' },
  });
  fireEvent.change(screen.getByLabelText('Access URL 1'), {
    target: { value: 'https://example.org/atlas,1' },
  });
  expect(
    decodeURIComponent(
      screen
        .getByRole('link', { name: 'Export Access Links CSV' })
        .getAttribute('href')!
    )
  ).toContain('"umn","https://example.org/atlas,1"');
  tab('Description');
  expect(screen.getByLabelText('Title')).toHaveValue('New atlas');
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByText('Changes saved.');
  const saved = JSON.parse(String(patches[0].body));
  expect(saved.access_links).toEqual([
    { institution_code: 'umn', access_url: 'https://example.org/atlas,1' },
  ]);
  expect(saved.distributions).toBeUndefined();
});

it('keeps read-only labels and related tables in profile order', async () => {
  setup();
  await screen.findByLabelText('Title');
  const before = (a: string, b: string) =>
    expect(
      screen
        .getByText(a, { exact: true })
        .compareDocumentPosition(screen.getByText(b, { exact: true })) &
        Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  tab('Collection Management');
  before('Source ID', 'Set ID');
  tab('Categories');
  before('Language', 'Language String');
  before('Language String', 'Local Collection');
  tab('System');
  before('Updated At', 'Modified');
  tab('Distributions');
  const panel = within(screen.getByRole('tabpanel'));
  expect(
    panel
      .getByText('Format')
      .compareDocumentPosition(panel.getByText('Distributions')) &
      Node.DOCUMENT_POSITION_FOLLOWING
  ).toBeTruthy();
  before('Access Links', 'File Size');
  tab('Temporal');
  fireEvent.click(screen.getByRole('button', { name: 'Date Range' }));
  expect(screen.getByPlaceholderText('YYYY-YYYY')).toBeVisible();
});
