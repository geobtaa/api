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
}: {
  selected?: string[];
  total?: number;
  onPublished?: (message: string) => void;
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
      canPublishGroup
      onPublished={onPublished}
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
    screen.getByRole('button', { name: 'Select all 1005 matching Resources' })
  );
  await screen.findByRole('alert');
  fireEvent.click(screen.getByRole('button'));
  expect(
    await screen.findByRole('link', { name: 'Review saved selection' })
  ).toHaveAttribute('href', '/resources/selections/saved');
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
  async ({ selected, label, total }) => {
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
        screen.queryByRole('button', { name: 'Bulk Actions' })
      ).not.toBeInTheDocument();
      fireEvent.click(
        screen.getByRole('button', { name: 'Select all 31 matching Resources' })
      );
    }
    fireEvent.click(
      await screen.findByRole('button', { name: 'Bulk Actions' })
    );
    const publish = await screen.findByRole('button', { name: 'Publish' });
    expect(screen.getByText(label, { exact: false })).toBeVisible();
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
      q: 'County',
      set_id: 'scope',
      filters: { provider: ['University'] },
      ...(selected.length && { ids: ['one', 'two'] }),
    });
    fireEvent.click(publish);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await waitFor(() => expect(onPublished).toHaveBeenCalledOnce());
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
