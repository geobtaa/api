import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import { ResourceSetField } from './ResourceSetField';
import { describeSetChange } from './resourceSet';
import type { Resource } from './ResourcePages';

const item: Resource = {
  id: 'map/1',
  set_id: 'county',
  set_title: 'County maps',
  source_id: 'county-source',
  can_associate: true,
  publication_state: 'published',
  lock_version: 4,
  metadata: { dct_title_s: 'Map' },
};
const json = (value: unknown) => new Response(JSON.stringify(value));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function setup(record: Resource = item) {
  const mutations: { url: string; body: unknown }[] = [];
  let current: Resource = record;
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === 'PUT') {
      const body = JSON.parse(String(options.body));
      mutations.push({ url, body });
      current = {
        ...current,
        set_id: body.target_set_id,
        set_title: body.target_set_id ? 'State maps' : null,
        source_id: body.target_set_id ? 'state-source' : null,
        lock_version: current.lock_version + 1,
      };
      return json({ lock_version: current.lock_version });
    }
    if (url.includes('/sets?'))
      return json({
        items: [
          { set_id: 'county', title: 'County maps', status: 'active' },
          // Retired Sets come back only when the picker asks for status=all.
          ...(url.includes('status=all')
            ? [{ set_id: 'state', title: 'State maps', status: 'retired' }]
            : []),
        ],
        total: 2,
        offset: 0,
        limit: 25,
      });
    return json(current);
  });
  vi.stubGlobal('fetch', fetch);
  const onChanged = vi.fn();
  render(
    <RouterProvider
      router={createMemoryRouter([
        {
          path: '/',
          element: (
            <ResourceSetField
              item={record}
              onSavingChange={vi.fn()}
              onChanged={onChanged}
            />
          ),
        },
      ])}
    />
  );
  return { mutations, onChanged };
}

it('changes the Set directly with no confirmation or reason', async () => {
  const { mutations, onChanged } = setup();
  expect(screen.getByRole('link', { name: 'County maps' })).toHaveAttribute(
    'href',
    '/sets/county'
  );
  fireEvent.click(screen.getByRole('button', { name: 'Change Set' }));
  // The current Set is not offered; retired Sets are labeled but allowed.
  const choice = await screen.findByRole('button', {
    name: 'State maps (state) · retired',
  });
  expect(
    screen.queryByRole('button', { name: /County maps \(county\)/ })
  ).not.toBeInTheDocument();
  fireEvent.click(choice);
  await waitFor(() => expect(onChanged).toHaveBeenCalled());
  expect(mutations).toEqual([
    {
      url: '/api/v1/admin/resources/~bWFwLzE/set',
      body: {
        source_set_id: 'county',
        target_set_id: 'state',
        resource_version: 4,
      },
    },
  ]);
  expect(onChanged.mock.calls[0][0]).toMatchObject({
    id: 'map/1',
    set_id: 'state',
    lock_version: 5,
  });
  expect(onChanged.mock.calls[0][1]).toBe(5);
  expect(await screen.findByRole('status')).toHaveTextContent(
    'Managing Set changed to State maps.'
  );
});

it('clears the Set to make the Resource standalone', async () => {
  const { mutations, onChanged } = setup();
  fireEvent.click(screen.getByRole('button', { name: 'Remove from Set' }));
  await waitFor(() => expect(onChanged).toHaveBeenCalled());
  expect(mutations[0].body).toEqual({
    source_set_id: 'county',
    target_set_id: null,
    resource_version: 4,
  });
  expect(onChanged.mock.calls[0][0]).toMatchObject({
    id: 'map/1',
    set_id: null,
  });
});

it('offers first assignment for a standalone Resource and hides controls without access', () => {
  setup({ ...item, set_id: null, set_title: null, source_id: null });
  expect(screen.getByText('None (standalone)')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Assign Set' })).toBeEnabled();
  expect(
    screen.queryByRole('button', { name: 'Remove from Set' })
  ).not.toBeInTheDocument();
  cleanup();
  setup({ ...item, can_associate: false });
  expect(
    screen.queryByRole('button', { name: 'Change Set' })
  ).not.toBeInTheDocument();
});

it('summarizes batch changes with per-row exclusions', () => {
  expect(
    describeSetChange(
      {
        target_set_id: 'state',
        changed: 3,
        unchanged: 1,
        excluded: 1,
        exclusion_reasons: { 'Changed since the selection was saved': 1 },
        exclusions: [
          {
            resource_id: 'map-3',
            reason: 'Changed since the selection was saved',
          },
        ],
      },
      'State maps'
    )
  ).toBe(
    'Moved 3 Resources to State maps. 1 Resource already there. 1 Resource excluded: map-3 (Changed since the selection was saved).'
  );
  expect(
    describeSetChange(
      {
        target_set_id: null,
        changed: 1,
        unchanged: 0,
        excluded: 0,
        exclusion_reasons: {},
        exclusions: [],
      },
      null
    )
  ).toBe('Moved 1 Resource out of their Sets (now standalone).');
});

async function setupConcurrentEdit() {
  const { ResourceEditor } = await import('./ResourceEditor');
  const contract = (await import('./editor.contract.fixture.json')).default;
  const record = {
    ...item,
    editable: true,
    distributions: [],
    source_record: {},
    import_warnings: [],
  };
  let finishRefresh!: () => void;
  const pending = new Promise<void>((resolve) => {
    finishRefresh = resolve;
  });
  const refresh = vi.fn(async () => {
    await pending;
    return json({
      ...record,
      lock_version: 6,
      set_id: null,
      set_title: null,
      source_id: null,
      metadata: { dct_title_s: 'Colleague title' },
    });
  });
  vi.stubGlobal('fetch', async (url: string, options?: RequestInit) => {
    if (url.includes('/contracts/resources')) return json(contract);
    if (options?.method === 'PUT') return json({ lock_version: 5 });
    return refresh();
  });
  const onSaved = vi.fn();
  render(
    <RouterProvider
      router={createMemoryRouter([
        {
          path: '/',
          element: <ResourceEditor item={record} onSaved={onSaved} />,
        },
      ])}
    />
  );
  const title = await screen.findByLabelText('Title (required)');
  return { title, refresh, finishRefresh, onSaved };
}

it('locks the editor until the Set change and Resource refresh finish', async () => {
  const { title, refresh, finishRefresh } = await setupConcurrentEdit();
  expect(title).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Remove from Set' }));
  expect(title).toBeDisabled();
  await waitFor(() => expect(refresh).toHaveBeenCalled());
  expect(title).toBeDisabled();
  finishRefresh();
  await waitFor(() => expect(title).toBeEnabled());
  expect(title).toHaveValue('Colleague title');
});

it('compares before adopting a colleague’s newer version over unsaved edits', async () => {
  const { title, finishRefresh, onSaved } = await setupConcurrentEdit();
  fireEvent.change(title, {
    target: { value: 'My draft title' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Remove from Set' }));
  finishRefresh();
  expect(
    await screen.findByRole('heading', { name: 'Review saved version 6' })
  ).toBeVisible();
  expect(onSaved).not.toHaveBeenCalled();
  expect(title).toHaveValue('My draft title');
});
