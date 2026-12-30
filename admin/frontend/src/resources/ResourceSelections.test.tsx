import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { useState } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import {
  ResourceSelectionPage,
  SaveSelection,
  type SavedSelection,
} from './ResourceSelections';

import * as features from '../config/features';

const json = (value: unknown) => new Response(JSON.stringify(value));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
function SelectionToolbar({
  selected = [],
  total = 1005,
  onPublished = vi.fn(),
  onDelete,
}: {
  selected?: string[];
  total?: number;
  onPublished?: (message: React.ReactNode) => void;
  onDelete?: () => void;
}) {
  const [saved, save] = useState<SavedSelection | null>(null);
  return (
    <SaveSelection
      allMatches={saved}
      selectAll={save}
      q="County"
      setId="scope"
      filters='{"provider":["University"]}'
      total={total}
      selected={selected}
      paged
      canSelect
      canPublishGroup
      onPublished={onPublished}
      onDelete={onDelete}
    />
  );
}
it('saves all matching predicates with an idempotent retry', async () => {
  const fetch = vi
    .fn()
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce(json({ selection_id: 'saved', total: 1005 }));
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter>
      <SelectionToolbar />
    </MemoryRouter>
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Select all 1,005 matches' })
  );
  await screen.findByRole('alert');
  fireEvent.click(screen.getByRole('button'));
  expect(
    await screen.findByRole('button', { name: 'Clear selection' })
  ).toBeVisible();
  expect(fetch.mock.calls[0][1].headers['Idempotency-Key']).toBe(
    fetch.mock.calls[1][1].headers['Idempotency-Key']
  );
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({
    q: 'County',
    set_id: 'scope',
    filters: { provider: ['University'] },
  });
});
it('shows saved/current versions, paginates and hides results after revocation', async () => {
  const fetch = vi.fn(async () =>
    json({
      total: 101,
      validation_set_id: 'scope',
      items: [
        {
          resource_id: 'one',
          set_id: 'scope',
          resource_version: 1,
          current_version: 2,
          publication_blocker:
            'Publication cannot change while this Resource is retired.',
        },
        {
          resource_id: 'two',
          set_id: 'scope',
          resource_version: 1,
          current_version: 1,
        },
      ],
    })
  );
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter initialEntries={['/resources/selections/saved']}>
      <Routes>
        <Route
          path="/resources/selections/:selectionId"
          element={<ResourceSelectionPage />}
        />
      </Routes>
    </MemoryRouter>
  );
  await screen.findByText('Changed since selection');
  expect(
    screen.getByText(
      'Publication cannot change while this Resource is retired.'
    )
  ).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Validate saved selection' })
  ).not.toBeInTheDocument();
  expect(screen.getByText('Unchanged')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Next selection page' }));
  await waitFor(() =>
    expect(fetch).toHaveBeenCalledWith(
      expect.stringContaining('offset=100'),
      expect.anything()
    )
  );
  await screen.findByRole('table');
  fireEvent.click(
    screen.getByRole('button', { name: 'Previous selection page' })
  );
  await screen.findByRole('table');
  fetch.mockRejectedValue(new Error('revoked'));
  fireEvent.click(screen.getByRole('button', { name: 'Refresh selection' }));
  await screen.findByRole('alert');
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
});

it('submits the saved selection with a stable key after a lost response', async () => {
  vi.spyOn(
    features as { showWorkManagement: boolean },
    'showWorkManagement',
    'get'
  ).mockReturnValue(true);
  let attempts = 0;
  const fetch = vi.fn(async (url: string) => {
    if (url === '/api/v1/admin/jobs') {
      attempts += 1;
      if (attempts === 1) throw new Error('offline');
      return json({ job_id: 'job-one' });
    }
    return json({ total: 1005, items: [], validation_set_id: 'scope' });
  });
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter initialEntries={['/resources/selections/saved']}>
      <Routes>
        <Route
          path="/resources/selections/:selectionId"
          element={<ResourceSelectionPage />}
        />
        <Route path="/jobs/:jobId" element={<p>Durable job progress</p>} />
      </Routes>
    </MemoryRouter>
  );
  fireEvent.click(
    await screen.findByRole('button', { name: 'Validate saved selection' })
  );
  await screen.findByRole('alert');
  fireEvent.click(
    screen.getByRole('button', { name: 'Validate saved selection' })
  );
  await screen.findByText('Durable job progress');
  const calls = vi
    .mocked(fetch)
    .mock.calls.filter(([url]) => url === '/api/v1/admin/jobs') as unknown as [
    string,
    RequestInit,
  ][];
  expect(calls[0][1].headers).toEqual(calls[1][1].headers);
  expect(JSON.parse(calls[0][1].body as string)).toEqual({
    set_id: 'scope',
    selection_id: 'saved',
  });
});

it.each([
  { selected: [], label: 'All 31 matches', total: 31 },
  { selected: ['two', 'one'], label: '2 selected', total: 2 },
])(
  'applies publication to $label with the current search constraints',
  async ({ selected, total }) => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(json({ selection_id: 'saved', total }))
      .mockResolvedValueOnce(
        json({
          counts: { draft: total - 1, published: 1 },
          revision: 'snapshot',
          excluded: 0,
        })
      )
      .mockResolvedValueOnce(json({ changed: total - 1, target: 'published' }));
    vi.stubGlobal('fetch', fetch);
    const onPublished = vi.fn();
    render(
      <MemoryRouter>
        <SelectionToolbar
          total={31}
          selected={selected}
          onPublished={onPublished}
        />
      </MemoryRouter>
    );
    if (!selected.length) {
      expect(
        screen.queryByRole('button', { name: 'Actions' })
      ).not.toBeInTheDocument();
      fireEvent.click(
        screen.getByRole('button', { name: 'Select all 31 matches' })
      );
    }
    fireEvent.click(await screen.findByRole('button', { name: 'Actions' }));
    const publish = await screen.findByRole('button', { name: 'Publish' });
    expect(publish).toBeEnabled();
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
      q: 'County',
      set_id: 'scope',
      filters: { provider: ['University'] },
      ...(selected.length && { ids: ['one', 'two'] }),
    });
    fireEvent.click(publish);
    const action = total === 2 ? 'Publish 1 Resource' : 'Publish 30 Resources';
    const dialog = screen.getByRole('dialog', { name: action + '?' });
    expect(dialog).toHaveTextContent(
      selected.length
        ? '2 Resources selected on this page'
        : 'All 31 matches across all pages'
    );
    expect(
      screen.getByText('Already published').nextElementSibling
    ).toHaveTextContent('1');
    expect(dialog).toHaveTextContent('unless suppressed');
    expect(fetch).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByRole('button', { name: 'Actions' })).toHaveFocus();
    expect(fetch).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: 'Actions' }));
    fireEvent.click(screen.getByRole('button', { name: 'Publish' }));
    fireEvent.click(screen.getByRole('button', { name: action }));
    await waitFor(() => expect(onPublished).toHaveBeenCalledOnce());
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(fetch.mock.calls[2][0]).toBe(
      '/api/v1/admin/resources/selections/saved/publication'
    );
    expect(fetch.mock.calls[2][1].method).toBe('PUT');
    expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({
      revision: 'snapshot',
      target: 'published',
    });
  }
);

it('requires a new selection when a Resource changes during confirmation', async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(json({ selection_id: 'saved', total: 31 }))
    .mockResolvedValueOnce(
      json({
        counts: { draft: 5, published: 22, unpublished: 1 },
        revision: 'old',
        excluded: 3,
        exclusion_reasons: { 'Retired Resource': 3 },
      })
    )
    .mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          detail: {
            code: 'stale_selection',
            message: 'Resources changed. Select the search results again.',
          },
        }),
        { status: 409 }
      )
    );
  vi.stubGlobal('fetch', fetch);
  const onPublished = vi.fn();
  render(
    <MemoryRouter>
      <SelectionToolbar total={31} onPublished={onPublished} />
    </MemoryRouter>
  );
  fireEvent.click(screen.getByText('Select all 31 matches'));
  const trigger = await screen.findByRole('button', { name: 'Actions' });
  fireEvent.click(trigger);
  fireEvent.click(await screen.findByRole('button', { name: 'Unpublish' }));
  expect(screen.getByRole('dialog')).toHaveTextContent('3 · Retired Resource');
  expect(fetch).toHaveBeenCalledTimes(2);
  fireEvent.click(
    screen.getByRole('button', { name: 'Unpublish 27 Resources' })
  );
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Select the search results again'
  );
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(trigger).toBeDisabled();
  expect(onPublished).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Refresh results' }));
  expect(onPublished).toHaveBeenCalledWith('');
  expect(fetch).toHaveBeenCalledTimes(3);
});

it('shows exclusion counts and lets staff inspect the same saved selection', async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(json({ selection_id: 'saved', total: 198 }))
    .mockResolvedValueOnce(
      json({
        counts: { draft: 195 },
        revision: 'snapshot',
        excluded: 3,
        exclusion_reasons: { 'Retired Resource': 3 },
      })
    );
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter initialEntries={['/resources']}>
      <Routes>
        <Route path="/resources" element={<SelectionToolbar total={198} />} />
        <Route
          path="/resources/selections/saved"
          element={<p>Selection review</p>}
        />
      </Routes>
    </MemoryRouter>
  );
  fireEvent.click(screen.getByText('Select all 198 matches'));
  fireEvent.click(await screen.findByText('Actions'));
  expect(await screen.findByText('3 ineligible')).toBeVisible();
  expect(screen.queryByRole('group', { name: 'Selection' })).toBeNull();
  expect(screen.queryByRole('group', { name: 'Resource Updates' })).toBeNull();
  expect(screen.getByText('3 · Retired Resource')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Publish' })).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Set as Draft' })).toBeDisabled();
  expect(screen.queryByText('Delete selected')).toBeNull();
  fireEvent.click(screen.getByText('Review affected Resources'));
  await screen.findByText('Selection review');
  expect(fetch).toHaveBeenCalledTimes(2);
});

it.each([true, false])(
  'reviews all pages before deletion and checks the preview count (matches %s)',
  async (matches) => {
    vi.spyOn(HTMLDialogElement.prototype, 'showModal').mockImplementation(
      function (this: HTMLDialogElement) {
        this.open = true;
      }
    );
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(json({ selection_id: 'saved', total: 198 }))
      .mockResolvedValueOnce(
        json({
          counts: {},
          excluded: 198,
          exclusion_reasons: { 'Retired Resource': 198 },
          revision: 'snapshot',
        })
      )
      .mockResolvedValueOnce(
        json({
          counts: { resources: matches ? 198 : 25 },
          can_cascade: false,
          sets_with_open_tasks: [],
          preview_hash: 'reviewed',
        })
      )
      .mockResolvedValueOnce(json({}));
    vi.stubGlobal('fetch', fetch);
    const done = vi.fn();
    render(
      <MemoryRouter>
        <SelectionToolbar total={198} onDelete={done} />
      </MemoryRouter>
    );
    fireEvent.click(screen.getByText('Select all 198 matches'));
    fireEvent.click(await screen.findByText('Actions'));
    expect(
      await screen.findByRole('button', { name: 'Publish' })
    ).toBeDisabled();
    const selection = screen.getByRole('group', { name: 'Selection' });
    expect(selection).toContainElement(screen.getByText('Delete selected'));
    fireEvent.click(screen.getByText('Delete selected'));
    expect(await screen.findByText(/across every page/)).toBeVisible();
    const spec = { kind: 'resources', selection_id: 'saved', cascade: false };
    expect(fetch.mock.calls[2][0]).toBe(
      '/api/v1/admin/catalog-deletions/preview'
    );
    expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual(spec);
    expect(fetch).toHaveBeenCalledTimes(3);
    if (!matches) {
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'selection count changed'
      );
      expect(
        screen.queryByRole('button', { name: 'Delete 198 Resources' })
      ).toBeNull();
      expect(done).not.toHaveBeenCalled();
      return;
    }
    const confirm = screen.getByRole('button', {
      name: 'Delete 198 Resources',
    });
    await waitFor(() => expect(confirm).toBeEnabled());
    fireEvent.click(confirm);
    await waitFor(() => expect(done).toHaveBeenCalledOnce());
    expect(fetch.mock.calls[3][0]).toBe('/api/v1/admin/catalog-deletions');
    expect(JSON.parse(fetch.mock.calls[3][1].body)).toEqual({
      ...spec,
      preview_hash: 'reviewed',
    });
  }
);

it('confirms only retired matches and preserves the selection after cancel', async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(json({ selection_id: 'saved', total: 31 }))
    .mockResolvedValueOnce(
      json({
        counts: { draft: 5, published: 22, unpublished: 1 },
        revision: 'snapshot',
        excluded: 3,
        restorable: 3,
        exclusion_reasons: { 'Use Restore to Draft for retired Resources.': 3 },
      })
    )
    .mockResolvedValueOnce(json({ target: 'draft', changed: 3 }));
  vi.stubGlobal('fetch', fetch);
  const onPublished = vi.fn();
  render(
    <MemoryRouter>
      <SelectionToolbar total={31} onPublished={onPublished} />
    </MemoryRouter>
  );
  fireEvent.click(screen.getByText('Select all 31 matches'));
  const trigger = await screen.findByRole('button', { name: 'Actions' });
  fireEvent.click(trigger);
  fireEvent.click(
    await screen.findByRole('button', { name: 'Restore to Draft' })
  );
  expect(screen.getByRole('dialog')).toHaveTextContent(
    'All 31 matches across all pages'
  );
  expect(
    screen.getByText('Will stay unchanged').nextElementSibling
  ).toHaveTextContent('28');
  expect(screen.getByRole('dialog')).toHaveTextContent('direct link');
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(trigger).toHaveFocus();
  expect(fetch).toHaveBeenCalledTimes(2);
  fireEvent.click(trigger);
  fireEvent.click(screen.getByRole('button', { name: 'Restore to Draft' }));
  fireEvent.click(
    screen.getByRole('button', { name: 'Restore 3 Resources to Draft' })
  );
  await waitFor(() =>
    expect(onPublished).toHaveBeenCalledWith(
      '3 Resources restored to draft. Geoportal refresh queued.'
    )
  );
  expect(fetch.mock.calls[2][0]).toBe(
    '/api/v1/admin/resources/selections/saved/publication'
  );
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({
    target: 'draft',
    restore_retired: true,
    revision: 'snapshot',
  });
});
